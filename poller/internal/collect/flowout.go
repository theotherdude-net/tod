package collect

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"math"
	"net/netip"
	"sync"
	"time"

	"github.com/google/uuid"
)

// An exporter is let in by its records, not only by its datagrams: one datagram
// can hold twenty times the records of another, and each is work. The rate is
// what the datagram limit passes at 30 records in each, the most NetFlow v5
// carries, so an exporter with datagrams no denser than that is never refused here.
const (
	flowRecord = refill / 30 // the wait one record costs, against the same ten seconds saved up as for datagrams
	flowDense  = 48          // bytes of a NetFlow v5 record. A datagram counts for at least one record in this many.
)

// FlowMessage is one publication. Record names the assignment for loss accounting.
type FlowMessage struct {
	Subject string
	Data    []byte
	Record  Record
	Rows    int
}

type flowSource struct {
	binding  uuid.UUID
	listener string
}

type flowState struct {
	exporter *Exporter
	owner    FlowOwner
	seen     time.Time
	credit   time.Duration // waits saved up, at most deviceBurst. Below zero the exporter is refused.
	reported time.Time
	report   flowReport
	changed  bool
}

type flowReport struct {
	Version   string    `json:"version"`
	Rate      *float64  `json:"rate"`
	Source    string    `json:"rate_source"`
	LastSeen  time.Time `json:"last_seen"`
	Packets   uint64    `json:"missing_packets"`
	Flows     uint64    `json:"missing_flows"`
	Awaiting  int       `json:"awaiting_template"`
	Unusable  int       `json:"unusable"`
	Datagrams uint64    `json:"datagrams"`
}

type flowRow struct {
	InIf          uint32      `json:"in_if"`
	OutIf         uint32      `json:"out_if"`
	Src           *netip.Addr `json:"src"`
	Dst           *netip.Addr `json:"dst"`
	Proto         uint8       `json:"proto"`
	ServicePort   uint16      `json:"service_port"`
	App           string      `json:"app"`
	AppSource     string      `json:"app_source"`
	Bytes         uint64      `json:"bytes"`
	Packets       uint64      `json:"packets"`
	Estimated     *uint64     `json:"bytes_estimated"`
	TimeEstimated bool        `json:"time_estimated"`
}

type flowBody struct {
	ID        uuid.UUID   `json:"id"`
	Seq       int         `json:"seq"`
	TenantID  string      `json:"tenant_id"`
	BindingID string      `json:"binding_id"`
	Revision  int64       `json:"binding_revision"`
	SiteID    *string     `json:"site_id"`
	DeviceID  string      `json:"device_id"`
	Minute    time.Time   `json:"minute"`
	Rows      []flowRow   `json:"rows"`
	Exporter  *flowReport `json:"exporter"`
}

// Flows decodes exports from assigned senders and holds them until their
// minute has settled. With no flow assignment it holds nothing.
type Flows struct {
	Agg *FlowAgg

	mu     sync.Mutex
	states map[flowSource]*flowState
}

func NewFlows() *Flows { return &Flows{Agg: NewFlowAgg(), states: map[flowSource]*flowState{}} }

func flowVersion(b []byte) string {
	if len(b) >= 4 {
		switch binary.BigEndian.Uint16(b) {
		case 5:
			return "netflow5"
		case 9:
			return "netflow9"
		case 10:
			return "ipfix"
		}
		if binary.BigEndian.Uint32(b) == 5 {
			return "sflow5"
		}
	}
	return ""
}

// Add decodes one datagram under its assignment and sums its flows. It returns
// the reason when the whole datagram was refused.
func (f *Flows) Add(b Binding, listener string, data []byte, received time.Time) string {
	owner, flows, why := f.decode(b, listener, data, received)
	if len(flows) > 0 {
		f.Agg.Add(owner, flows, received)
	}
	return why
}

// Refused notes a datagram of this assignment that arrived and was dropped
// before decoding, so the exporter's counts do not also call it lost on the way.
func (f *Flows) Refused(b Binding, listener string, data []byte) {
	f.mu.Lock()
	s := f.states[flowSource{b.ID, listener}]
	f.mu.Unlock()
	if s != nil && s.owner.Revision == b.Revision {
		s.exporter.Refused(data)
	}
}

// decode holds the one lock that orders decoding against a change of
// assignment, which closes the exporter's templates. Summing is done after it
// is released, so the minutes one exporter asks for do not hold up another.
func (f *Flows) decode(b Binding, listener string, data []byte, received time.Time) (FlowOwner, []Flow, string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	key := flowSource{b.ID, listener}
	s := f.states[key]
	if s != nil && s.owner.Revision != b.Revision {
		s.exporter.Close()
		s = nil
	}
	if s == nil {
		owner := FlowOwner{TenantID: b.TenantID.String(), DeviceID: b.DeviceID.String(), BindingID: b.ID.String(), Revision: b.Revision}
		if b.SiteID != uuid.Nil {
			owner.SiteID = b.SiteID.String()
		}
		s = &flowState{exporter: NewExporter(0), owner: owner, seen: received, credit: deviceBurst}
		f.states[key] = s
	}
	if received.After(s.seen) {
		s.credit = min(deviceBurst, s.credit+min(received.Sub(s.seen), deviceBurst))
		s.seen = received
	}
	if s.credit < 0 {
		s.exporter.Refused(data)
		return s.owner, nil, "rate_limit"
	}
	s.changed = true
	r := &s.report
	r.Datagrams++
	if received.After(r.LastSeen) {
		r.LastSeen = received
	}
	flows, skipped := DecodeFlows(s.exporter, data, received)
	// Charged once read, so the datagram that goes past the rate is the last one read.
	s.credit -= flowRecord * time.Duration(max(len(flows)+skipped.Unusable, len(data)/flowDense, 1))
	if skipped.Reason != "" {
		return s.owner, nil, "invalid"
	}
	r.Version = flowVersion(data)
	r.Packets += skipped.MissingPackets
	r.Flows += skipped.MissingFlows
	r.Awaiting += skipped.AwaitingTemplate
	r.Unusable += skipped.Unusable
	if len(flows) > 0 {
		r.Rate, r.Source = nil, flows[0].RateSource
		if rate := flows[0].Rate; rate > 0 {
			r.Rate = &rate
		}
	}
	return s.owner, flows, ""
}

func flowMessage(o FlowOwner, body flowBody) FlowMessage {
	body.TenantID, body.BindingID, body.Revision, body.DeviceID = o.TenantID, o.BindingID, o.Revision, o.DeviceID
	device := o.DeviceID
	m := FlowMessage{Subject: "telemetry.flows.main." + o.TenantID + "." + o.BindingID, Rows: max(1, len(body.Rows)),
		Record: Record{TenantID: o.TenantID, BindingID: o.BindingID, Revision: o.Revision, DeviceID: &device, Source: "flow"}}
	if o.SiteID != "" {
		body.SiteID = &o.SiteID
	}
	if data, err := json.Marshal(body); err == nil && len(data) <= batchBytes {
		m.Data = data
	}
	return m
}

// Messages returns what is ready to publish and forgets exporters that have
// gone quiet. An exporter's counts go out at most once a minute, and only
// after it sent something. A message without Data could not be encoded.
func (f *Flows) Messages(now time.Time) []FlowMessage {
	// Encoding and sorting are done without the lock that decoding waits for.
	var out []FlowMessage
	for _, s := range f.reports(now) {
		out = append(out, flowMessage(s.owner, flowBody{ID: uuid.New(), Minute: s.report.LastSeen.Truncate(time.Minute), Rows: []flowRow{}, Exporter: &s.report}))
	}
	for _, batch := range f.Agg.Emit(now) {
		id := uuid.New()
		rows := make([]flowRow, len(batch.Rows))
		for i, r := range batch.Rows {
			rows[i] = flowRow{InIf: r.InIf, OutIf: r.OutIf, Proto: r.Proto, ServicePort: r.ServicePort, App: r.App, AppSource: r.AppSource,
				Bytes: min(r.Bytes, math.MaxInt64), Packets: min(r.Packets, math.MaxInt64), TimeEstimated: r.TimeEstimated}
			if r.Src.IsValid() {
				rows[i].Src, rows[i].Dst = &r.Src, &r.Dst
			}
			if r.Estimated != nil {
				estimated := min(*r.Estimated, math.MaxInt64)
				rows[i].Estimated = &estimated
			}
		}
		for start := 0; start < len(rows); start += batchRecords {
			body := flowBody{ID: id, Seq: start, Minute: batch.Minute, Rows: rows[start:min(start+batchRecords, len(rows))]}
			out = append(out, flowMessage(batch.Owner, body))
		}
	}
	return out
}

// reports takes the counts that are due and forgets idle exporters.
func (f *Flows) reports(now time.Time) []flowState {
	f.mu.Lock()
	defer f.mu.Unlock()
	var due []flowState
	for key, s := range f.states {
		if s.changed && now.Sub(s.reported) >= time.Minute {
			due = append(due, flowState{owner: s.owner, report: s.report})
			s.report, s.changed, s.reported = flowReport{}, false, now
		}
		if now.Sub(s.seen) > flowTemplateAge {
			s.exporter.Close()
			delete(f.states, key)
		}
	}
	return due
}

// Run publishes what is ready every ten seconds, and everything held when ctx ends.
func (f *Flows) Run(ctx context.Context, send Publish, drop func(Record, string, int)) {
	ticker := time.NewTicker(10 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			drain, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
			f.publish(drain, time.Now().Add(2*flowTemplateAge), send, drop)
			cancel()
			return
		case <-ticker.C:
			f.publish(ctx, time.Now(), send, drop)
		}
	}
}

func (f *Flows) publish(ctx context.Context, now time.Time, send Publish, drop func(Record, string, int)) {
	// The bytes of these flows are stored. Their addresses are not.
	for o, n := range f.Agg.Over() {
		device := o.DeviceID
		r := Record{TenantID: o.TenantID, BindingID: o.BindingID, Revision: o.Revision, DeviceID: &device, Source: "flow"}
		for i, reason := range [2]string{"key_share", "key_table"} {
			if n[i] > 0 {
				drop(r, reason, int(min(n[i], math.MaxInt32)))
			}
		}
	}
	for _, m := range f.Messages(now) {
		reason := "invalid"
		if m.Data != nil {
			reason = deliver(ctx, send, m.Subject, m.Data)
		}
		if reason != "" {
			drop(m.Record, reason, m.Rows)
		}
	}
}
