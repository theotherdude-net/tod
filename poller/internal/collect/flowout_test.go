package collect

import (
	"context"
	"encoding/json"
	"fmt"
	"net/netip"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/google/uuid"
)

type flowWire struct {
	ID       uuid.UUID `json:"id"`
	Seq      int       `json:"seq"`
	Tenant   uuid.UUID `json:"tenant_id"`
	Binding  uuid.UUID `json:"binding_id"`
	Revision int64     `json:"binding_revision"`
	Device   uuid.UUID `json:"device_id"`
	Minute   time.Time `json:"minute"`
	Rows     []struct {
		Src, Dst      *string
		Proto         uint8
		ServicePort   uint16  `json:"service_port"`
		App           string  `json:"app"`
		AppSource     string  `json:"app_source"`
		Bytes         uint64  `json:"bytes"`
		Estimated     *uint64 `json:"bytes_estimated"`
		TimeEstimated bool    `json:"time_estimated"`
	} `json:"rows"`
	Exporter *struct {
		Version   string    `json:"version"`
		Rate      *float64  `json:"rate"`
		Source    string    `json:"rate_source"`
		LastSeen  time.Time `json:"last_seen"`
		Packets   uint64    `json:"missing_packets"`
		Flows     uint64    `json:"missing_flows"`
		Awaiting  int       `json:"awaiting_template"`
		Unusable  int       `json:"unusable"`
		Datagrams uint64    `json:"datagrams"`
	} `json:"exporter"`
}

// flowIngress assigns two exporters in different organizations to the NetFlow listener.
func flowIngress(t *testing.T) (*Ingress, []Binding, func(Binding, []byte, time.Time)) {
	t.Helper()
	_, rows := fixture(t)
	for i := range rows {
		rows[i].Path, rows[i].Listener, rows[i].Protocol = "local", "netflow", "flow"
	}
	rows[1].Address = ip("192.0.2.77")
	c := NewControl(exported)
	in := NewIngress(c, DecodeEvent)
	in.Flows = NewFlows()
	s, err := NewSources("main", exported.Add(-time.Second), exported.Add(59*time.Second), rows)
	if err != nil {
		t.Fatal(err)
	}
	c.Limit.Assign(s)
	c.Sources.Store(s)
	sock := &Socket{Listener: "netflow"}
	return in, rows, func(b Binding, data []byte, at time.Time) {
		in.handle(Packet{Data: data, ID: uuid.New(), ReceivedAt: at, Address: b.Address,
			Path: sock.path(b.Address, false, c.Sources.Load())}, at)
	}
}

func wire(t *testing.T, messages []FlowMessage) []flowWire {
	t.Helper()
	out := make([]flowWire, len(messages))
	for i, m := range messages {
		if err := json.Unmarshal(m.Data, &out[i]); err != nil {
			t.Fatal(err)
		}
		if want := fmt.Sprintf("telemetry.flows.main.%s.%s", out[i].Tenant, out[i].Binding); m.Subject != want || len(m.Data) > batchBytes {
			t.Fatalf("subject %s for %s, %d bytes", m.Subject, want, len(m.Data))
		}
	}
	return out
}

func TestFlowsReachTheirOwnOrganization(t *testing.T) {
	in, rows, send := flowIngress(t)
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}
	send(rows[0], v5(100, 600_000, 0, one), exported)
	send(rows[0], v5(105, 600_000, 0, one), exported.Add(time.Second)) // four records never arrived
	one.bytes = 70
	send(rows[1], v5(1, 600_000, 0, one), exported)
	// Counts go out at once. Flows wait for their minute to settle.
	got := wire(t, in.Flows.Messages(exported.Add(time.Second)))
	if len(got) != 2 || len(got[0].Rows)+len(got[1].Rows) != 0 {
		t.Fatalf("before the minute settled: %+v", got)
	}
	got = append(got, wire(t, in.Flows.Messages(exported.Add(time.Hour)))...)
	bytes, reports := map[uuid.UUID]uint64{}, 0
	for _, m := range got {
		var b Binding
		for _, row := range rows {
			if row.ID == m.Binding {
				b = row
			}
		}
		if m.Tenant != b.TenantID || m.Device != b.DeviceID || m.Revision != b.Revision {
			t.Fatalf("message does not carry its assignment: %+v", m)
		}
		for _, r := range m.Rows {
			bytes[m.Tenant] += r.Bytes
			if *r.Src != "192.0.2.10" || *r.Dst != "198.51.100.20" || r.ServicePort != 443 || r.App != "https" || r.AppSource != "port" || r.Estimated != nil {
				t.Errorf("%+v", r)
			}
		}
		if e := m.Exporter; e != nil {
			reports++
			if e.Version != "netflow5" || e.Rate != nil || !e.LastSeen.After(exported.Add(-time.Second)) {
				t.Errorf("%+v", e)
			}
			if m.Binding == rows[0].ID && (e.Flows != 4 || e.Datagrams != 2) || m.Binding == rows[1].ID && e.Flows != 0 {
				t.Errorf("lost records: %+v", e)
			}
		}
	}
	if bytes[rows[0].TenantID] != 3000 || bytes[rows[1].TenantID] != 70 || reports != 2 {
		t.Errorf("bytes %v, %d exporter reports", bytes, reports)
	}
	if got := in.Flows.Messages(exported.Add(2 * time.Hour)); len(got) != 0 {
		t.Errorf("published again with nothing new: %d", len(got))
	}
}

func TestFlowsFromAnUnassignedSenderAreNotDecoded(t *testing.T) {
	in, rows, send := flowIngress(t)
	stranger := rows[0]
	stranger.Address = ip("203.0.113.9")
	send(stranger, v5(1, 600_000, 0, v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}), exported)
	send(rows[0], []byte{0, 5, 0, 9}, exported)
	send(rows[0], []byte("not a flow export"), exported)
	h := in.control.Health
	if len(in.Flows.Messages(exported.Add(time.Hour))) != 1 || in.Flows.Agg.Keys() != 0 || len(h.unmatched) != 1 ||
		h.drops[dropKey{rows[0].ID.String(), rows[0].Revision, "flow", "invalid"}] != 2 {
		t.Errorf("unmatched %v drops %v", h.unmatched, h.drops)
	}
}

func TestFlowsSplitALargeMinute(t *testing.T) {
	in, rows, send := flowIngress(t)
	for i := 0; i < 100; i++ {
		var flows []v5flow
		for j := 0; j < 25; j++ {
			n := i*25 + j
			flows = append(flows, v5flow{fmt.Sprintf("203.0.%d.%d", n>>8, n&255), "198.51.100.20", 3, 4, 1, uint32(100 + n), 598_000, 599_000, 51000, 443, 6})
		}
		send(rows[0], v5(uint32(i*25), 600_000, 0, flows...), exported)
	}
	got := wire(t, in.Flows.Messages(exported.Add(time.Hour)))
	seen, id, others := 0, uuid.Nil, 0
	for _, m := range got {
		if len(m.Rows) == 0 {
			continue
		}
		if id == uuid.Nil {
			id = m.ID
		}
		if m.ID != id || m.Seq != seen || len(m.Rows) > batchRecords {
			t.Fatalf("id %s seq %d after %d rows, %d rows", m.ID, m.Seq, seen, len(m.Rows))
		}
		seen += len(m.Rows)
		for _, r := range m.Rows {
			if r.Src == nil {
				others++
			}
		}
	}
	if seen != flowTop+1 || others != 1 {
		t.Errorf("%d rows, %d without addresses", seen, others)
	}
}

func TestFlowsReportWaitingAndForgetIdleExporters(t *testing.T) {
	in, rows, send := flowIngress(t)
	before := flowFields.Load()
	send(rows[0], v9(1, 0, set(256, basicRecord("192.0.2.10", "198.51.100.20", 900, 51000, 443, 6))), exported)
	send(rows[0], v9(2, 0, templateSet(0, 256, basic...)), exported.Add(time.Second))
	got := wire(t, in.Flows.Messages(exported.Add(2*time.Second)))
	if len(got) != 1 || len(got[0].Rows) != 0 || got[0].Exporter.Awaiting != 1 || got[0].Exporter.Version != "netflow9" {
		t.Fatalf("%+v", got)
	}
	if flowFields.Load() == before {
		t.Fatal("the template was not kept")
	}
	// A new revision is a new assignment: the old templates do not apply to it.
	rows[0].Revision++
	s, _ := NewSources("main", exported.Add(2*time.Second), exported.Add(60*time.Second), rows)
	in.control.Limit.Assign(s)
	in.control.Sources.Store(s)
	send(rows[0], v9(3, 0, set(256, basicRecord("192.0.2.10", "198.51.100.20", 900, 51000, 443, 6))), exported.Add(3*time.Second))
	got = wire(t, in.Flows.Messages(exported.Add(4*time.Second)))
	if len(got) != 1 || got[0].Exporter.Awaiting != 1 || got[0].Revision != rows[0].Revision || flowFields.Load() != before {
		t.Fatalf("%+v, fields %d", got, flowFields.Load()-before)
	}
	in.Flows.Messages(exported.Add(flowTemplateAge + time.Minute))
	if len(in.Flows.states) != 0 {
		t.Errorf("%d idle exporters kept", len(in.Flows.states))
	}
}

func TestFlowsCountWhichLimitTookTheDetail(t *testing.T) {
	in, rows, send := flowIngress(t)
	in.Flows.Agg.MaxExporterKeys = 3
	one := func(n int) []byte {
		return v5(uint32(n), 600_000, 0, v5flow{fmt.Sprintf("203.0.113.%d", n), "198.51.100.20", 3, 4, 1, 100, 598_000, 599_000, 51000, 443, 6})
	}
	for n := 1; n <= 5; n++ {
		send(rows[0], one(n), exported)
	}
	in.Flows.Agg.MaxKeys = 3 // the table is now full for everyone
	send(rows[1], one(9), exported)
	type drop struct {
		binding, reason string
		count           int
	}
	var drops []drop
	sent := 0
	in.Flows.publish(context.Background(), exported.Add(time.Hour), func(context.Context, string, []byte) error { sent++; return nil },
		func(r Record, reason string, count int) { drops = append(drops, drop{r.BindingID, reason, count}) })
	want := map[drop]bool{{rows[0].ID.String(), "key_share", 2}: true, {rows[1].ID.String(), "key_table", 1}: true}
	if len(drops) != 2 || !want[drops[0]] || !want[drops[1]] || drops[0] == drops[1] || sent != 4 {
		t.Errorf("%+v, %d sent", drops, sent)
	}
}

// spreadDatagram is the most one sender can ask for in one datagram: 12-byte
// IPFIX records, every one a different conversation that lasted an hour.
func spreadDatagram(seq uint32) []byte {
	template := templateSet(2, 300, field{8, 4}, field{12, 4}, field{1, 1}, field{150, 1}, field{151, 2})
	var body []byte
	for i := uint32(0); len(body)+12 <= MaxDatagram-16-len(template)-4-4; i++ {
		n := seq<<10 | i
		body = append(body, pack(ip("192.0.2.1"), netip.AddrFrom4([4]byte{198, byte(n >> 16), byte(n >> 8), byte(n)}), uint8(255), uint8(0), uint16(65535))...)
	}
	return ipfix(seq, 1, template, set(300, body))
}

// An exporter is charged for the records it sends, not for its datagrams: 678
// records in each, 200 times a second, are let in at the rate of 30 in each.
func TestFlowsChargeAnExporterByItsRecords(t *testing.T) {
	in, rows, _ := flowIngress(t)
	each, _ := DecodeFlows(NewExporter(0), spreadDatagram(0), exported)
	if len(each) < 600 {
		t.Fatalf("%d flows in a datagram", len(each))
	}
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}
	taken, refused := 0, 0
	for i := 0; i < 1000; i++ { // five seconds
		at := exported.Add(time.Duration(i) * 5 * time.Millisecond)
		switch why := in.Flows.Add(rows[0], "netflow", spreadDatagram(uint32(i)), at); why {
		case "":
			taken++
		case "rate_limit":
			refused++
		default:
			t.Fatal(why)
		}
		// The other organization's exporter is not charged for it.
		if why := in.Flows.Add(rows[1], "netflow", v5(uint32(i), 600_000, 0, one), at); why != "" {
			t.Fatal(why)
		}
	}
	// Ten seconds' worth to begin with, five seconds' worth since, and the datagram that went past.
	most := (10*6000+5*6000)/len(each) + 1
	if taken > most || taken < most-2 || taken+refused != 1000 {
		t.Errorf("%d datagrams of %d records taken, at most %d", taken, len(each), most)
	}
	keys := in.Flows.Agg.Keys()
	parts, bytes, _ := placed(in.Flows.Agg.Emit(exported.Add(time.Hour)), keys)
	t.Logf("%d of 1000 datagrams taken, %d records placed in %d minute parts", taken, taken*len(each), parts-1)
	if want := uint64(taken*len(each))*255 + 1000*1500; bytes != want || parts-1 > taken*len(each)*61 {
		t.Errorf("%d of %d bytes, %d minute parts", bytes, want, parts-1)
	}
	// It is let in again when it has waited.
	if why := in.Flows.Add(rows[0], "netflow", spreadDatagram(1000), exported.Add(6*time.Second)); why != "" {
		t.Error(why)
	}
}

// Whatever passes the limit on datagrams with 30 records in each, the most
// NetFlow v5 carries and what fits in 1,500 bytes, is never refused for its records.
func TestFlowsAnExporterInsideTheDatagramLimitIsNotCharged(t *testing.T) {
	in, rows, _ := flowIngress(t)
	full := make([]v5flow, 30)
	for i := range full {
		full[i] = v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}
	}
	var limit Limiter
	limit.Assign(in.control.Sources.Load())
	tenant, device := rows[0].TenantID.String(), rows[0].DeviceID.String()
	sent := 0
	// Everything the datagram limit lets through in six seconds, the saved-up 2,000 first.
	for at := exported; at.Before(exported.Add(6 * time.Second)); at = at.Add(time.Millisecond) {
		for range 5 {
			// The organization's own limit of 1,000 a second is not what is tested here.
			limit.tenants[tenant].count = 0
			if !limit.Allow(tenant, device, at) {
				break
			}
			sent++
			if why := in.Flows.Add(rows[0], "netflow", v5(uint32(sent*30), 600_000, 0, full...), at); why != "" {
				t.Fatalf("datagram %d at %s: %s", sent, at.Sub(exported), why)
			}
		}
	}
	if sent < 2000+5*200 {
		t.Errorf("%d datagrams sent", sent)
	}
}

// A datagram that cannot be decoded is charged for its size, so a sender
// cannot have dense ones read for nothing. An ordinary broken exporter is still called invalid.
func TestFlowsChargeAnUndecodedDatagramByItsSize(t *testing.T) {
	in, rows, _ := flowIngress(t)
	dense := spreadDatagram(0)
	dense = dense[:len(dense)-1] // shorter than its header says
	small := []byte("not a flow export")
	reasons := map[string]int{}
	for i := 0; i < 2000; i++ {
		reasons[in.Flows.Add(rows[0], "netflow", small, exported)]++
	}
	if reasons["invalid"] != 2000 {
		t.Fatalf("small: %v", reasons)
	}
	for i := 0; i < 2000; i++ {
		reasons[in.Flows.Add(rows[0], "netflow", dense, exported)]++
	}
	// 60,000 records' worth, less the 2,000 above, at 8,183 bytes and 48 bytes a record.
	if most := (60000-2000)/(len(dense)/48) + 1; reasons["invalid"] != 2000+most || reasons["rate_limit"] != 2000-most {
		t.Errorf("%v, want %d dense ones read", reasons, most)
	}
}

// Workers add for two exporters while the publisher takes what is ready. Nothing is lost or counted twice.
func TestFlowsAddWhileMessagesAreBuilt(t *testing.T) {
	in, rows, _ := flowIngress(t)
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}
	var wait sync.WaitGroup
	var messages []FlowMessage
	done := make(chan struct{})
	go func() {
		for i := 0; ; i++ {
			select {
			case <-done:
				messages = append(messages, in.Flows.Messages(exported.Add(3*time.Hour))...)
				done <- struct{}{}
				return
			default:
				// Some ticks find the minute settled, some do not.
				messages = append(messages, in.Flows.Messages(exported.Add(time.Duration(i%2)*time.Hour))...)
			}
		}
	}()
	var small, dense [2]atomic.Int64
	for n := 0; n < 4; n++ {
		wait.Go(func() {
			// Past its record rate an exporter is refused. What was taken must still add up.
			for i := 0; i < 200; i++ {
				for count, d := range map[*atomic.Int64][]byte{&small[n%2]: v5(uint32(i), 600_000, 0, one, one), &dense[n%2]: spreadDatagram(uint32(n*1000 + i))} {
					switch why := in.Flows.Add(rows[n%2], "netflow", d, exported); why {
					case "":
						count.Add(1)
					case "rate_limit":
					default:
						t.Error(why)
					}
				}
			}
		})
	}
	wait.Wait()
	done <- struct{}{}
	<-done
	bytes, datagrams := map[uuid.UUID]uint64{}, map[uuid.UUID]uint64{}
	for _, m := range wire(t, messages) {
		for _, r := range m.Rows {
			bytes[m.Tenant] += r.Bytes
		}
		if m.Exporter != nil {
			datagrams[m.Binding] += m.Exporter.Datagrams
		}
	}
	for i, row := range rows[:2] {
		few, many := uint64(small[i].Load()), uint64(dense[i].Load())
		want := few*2*1500 + many*uint64(len(spreadDatagram(0))-48)/12*255
		if bytes[row.TenantID] != want || datagrams[row.ID] != few+many || few == 0 || many == 0 {
			t.Errorf("%d of %d bytes, %d datagrams reported, %d and %d taken", bytes[row.TenantID], want, datagrams[row.ID], few, many)
		}
	}
	if in.Flows.Agg.Keys() != 0 {
		t.Errorf("%d keys left", in.Flows.Agg.Keys())
	}
}

// While one exporter's datagram is being summed, another organization's
// datagram is decoded and summed without waiting for it. The waits below only
// turn a hang into a failure. Nothing is measured.
func TestFlowsOneExporterDoesNotHoldUpAnother(t *testing.T) {
	in, rows, _ := flowIngress(t)
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}
	add := func(b Binding, seq uint32) chan string {
		done := make(chan string, 1)
		go func() { done <- in.Flows.Add(b, "netflow", v5(seq, 600_000, 0, one), exported) }()
		return done
	}
	if why := <-add(rows[0], 0); why != "" {
		t.Fatal(why)
	}
	state := in.Flows.states[flowSource{rows[0].ID, "netflow"}]
	// Holding the exporter's minutes stands for a datagram of its own that is still being summed.
	slow := in.Flows.Agg.lock(state.owner)
	first := add(rows[0], 1)
	for wait := time.Now(); time.Since(wait) < 5*time.Second; time.Sleep(time.Millisecond) {
		if in.Flows.mu.TryLock() {
			decoded := state.report.Datagrams == 2
			in.Flows.mu.Unlock()
			if decoded {
				break
			}
		}
	}
	select {
	case why := <-add(rows[1], 0):
		if why != "" || in.Flows.Agg.Keys() != 2 {
			t.Errorf("%q, %d keys", why, in.Flows.Agg.Keys())
		}
	case <-time.After(10 * time.Second):
		t.Error("the other organization's datagram waited for this exporter")
	}
	select {
	case <-first:
		t.Error("the exporter's own datagram did not wait its turn")
	default:
	}
	slow.mu.Unlock()
	if why := <-first; why != "" {
		t.Error(why)
	}
	bytes := map[uuid.UUID]uint64{}
	for _, m := range wire(t, in.Flows.Messages(exported.Add(time.Hour))) {
		for _, r := range m.Rows {
			bytes[m.Tenant] += r.Bytes
		}
	}
	if bytes[rows[0].TenantID] != 3000 || bytes[rows[1].TenantID] != 1500 {
		t.Errorf("%v", bytes)
	}
}

// Through the shared queue and the four workers the collector starts: one
// organization's exporter sends dense datagrams, another's sends ordinary ones.
// Judged on what was decoded and what was counted, never on how long it took.
func TestFlowsAnExporterOverItsRateCostsAnotherOrganizationNothing(t *testing.T) {
	_, rows := fixture(t)
	for i := range rows {
		rows[i].Path, rows[i].Listener, rows[i].Protocol = "local", "netflow", "flow"
	}
	rows[1].Address = ip("192.0.2.77")
	start := time.Now().UTC()
	c := NewControl(start)
	in := NewIngress(c, DecodeEvent)
	in.Flows = NewFlows()
	s, err := NewSources("main", start.Add(-time.Second), start.Add(59*time.Second), rows)
	if err != nil {
		t.Fatal(err)
	}
	c.Limit.Assign(s)
	c.Sources.Store(s)
	loud, quiet := rows[0], rows[1]
	if loud.TenantID == quiet.TenantID {
		t.Fatal("the fixture's exporters share an organization")
	}
	sock := &Socket{Listener: "netflow"}
	offer := func(b Binding, data []byte) {
		if why := in.Queue.Offer(Packet{Data: data, ID: uuid.New(), ReceivedAt: start, Address: b.Address, Path: sock.path(b.Address, false, s)}); why != "" {
			t.Fatal(why)
		}
	}
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}
	for i := 0; i < 900; i++ {
		offer(loud, spreadDatagram(uint32(i)))
		if i%10 == 0 {
			offer(quiet, v5(uint32(i), 600_000, 0, one))
		}
	}
	ctx, cancel := context.WithCancel(context.Background())
	var workers sync.WaitGroup
	for range 4 {
		workers.Go(func() { in.Worker(ctx) })
	}
	// The wait only turns a hang into a failure.
	for wait := time.Now(); len(in.Queue.packets) > 0 && time.Since(wait) < 2*time.Minute; {
		time.Sleep(time.Millisecond)
	}
	cancel()
	workers.Wait()
	if left := len(in.Queue.packets); left != 0 {
		t.Fatalf("%d datagrams were never handled", left)
	}
	decoded := func(b Binding) int { return int(in.Flows.states[flowSource{b.ID, "netflow"}].report.Datagrams) }
	each, _ := DecodeFlows(NewExporter(0), spreadDatagram(0), start)
	most := 60000/len(each) + 1 // what was saved up, and the datagram that went past it
	h := c.Health
	refused := h.drops[dropKey{loud.ID.String(), loud.Revision, "flow", "rate_limit"}]
	if decoded(quiet) != 90 || decoded(loud) != most || refused != int64(900-most) || len(h.drops) != 1 || len(h.unmatched) != 0 {
		t.Errorf("the other organization: %d of 90 decoded. The dense exporter: %d decoded, at most %d, %d refused. Drops %v, unmatched %v",
			decoded(quiet), decoded(loud), most, refused, h.drops, h.unmatched)
	}
	// The refusals go out under the exporter's own assignment, which is how they reach its organization's coverage.
	var report struct {
		Drops []struct {
			Binding  uuid.UUID `json:"binding_id"`
			Revision int64     `json:"revision"`
			Source   string    `json:"source"`
			Reason   string    `json:"reason"`
			Count    int64     `json:"count"`
		} `json:"drops"`
	}
	if err := json.Unmarshal(h.Frame(), &report); err != nil || len(report.Drops) != 1 {
		t.Fatalf("%v, %+v", err, report)
	}
	if d := report.Drops[0]; d.Binding != loud.ID || d.Revision != loud.Revision || d.Source != "flow" || d.Reason != "rate_limit" || d.Count != refused {
		t.Errorf("%+v", d)
	}
	// What was taken is all there, each organization's under its own name.
	bytes := map[uuid.UUID]uint64{}
	for _, m := range wire(t, in.Flows.Messages(start.Add(time.Hour))) {
		for _, r := range m.Rows {
			bytes[m.Tenant] += r.Bytes
		}
	}
	if bytes[quiet.TenantID] != 90*1500 || bytes[loud.TenantID] != uint64(most*len(each))*255 {
		t.Errorf("%v", bytes)
	}
}

// A datagram the collector itself refused is counted once, as its own drop
// with its own reason. The exporter's sequence then shows a gap, and that gap
// is not also reported as records or packets lost on the way.
func TestADatagramTheCollectorRefusedIsNotAlsoCountedAsLostOnTheWay(t *testing.T) {
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}
	record := basicRecord("192.0.2.10", "198.51.100.20", 900, 51000, 443, 6)
	sampled := flowSample(1000, 3, 4, raw(1514, ethernet(0x0800, ipv4(6, "192.0.2.10", "198.51.100.20", 51000, 443))))
	// The n-th datagram of an export that loses nothing: one record in each.
	protocols := map[string]func(n uint32) []byte{
		"NetFlow v5": func(n uint32) []byte { return v5(n, 600_000, 0, one) },
		"NetFlow v9": func(n uint32) []byte { return v9(n, 1, templateSet(0, 256, basic...), set(256, record)) },
		"IPFIX":      func(n uint32) []byte { return ipfix(n, 1, templateSet(2, 256, basic...), set(256, record)) },
		"sFlow":      func(n uint32) []byte { return sflowDatagram(n, sampled) },
	}
	for name, datagram := range protocols {
		for _, cause := range []string{"nothing refused", "datagram rate", "record rate", "queue full"} {
			in, rows, _ := flowIngress(t)
			b, key := rows[0], flowSource{rows[0].ID, "netflow"}
			packet := func(data []byte, from netip.Addr) Packet {
				return Packet{Data: data, ID: uuid.New(), ReceivedAt: exported, Address: from,
					Path: (&Socket{Listener: "netflow"}).path(from, false, in.control.Sources.Load())}
			}
			in.offer(packet(datagram(1), b.Address))
			workOff(t, in, 1, exported)
			if in.Flows.states[key] == nil || in.Flows.states[key].report.Datagrams != 1 {
				t.Fatalf("%s: the first datagram was not decoded", name)
			}
			want := dropKey{b.ID.String(), b.Revision, "flow", "rate_limit"}
			device := in.control.Limit.tenants[b.TenantID.String()].devices[b.DeviceID.String()]
			switch cause {
			case "nothing refused":
				want = dropKey{}
			case "datagram rate":
				device.credit = 0
			case "record rate":
				in.Flows.states[key].credit = -1
			case "queue full":
				want = dropKey{Source: "flow", Reason: "overload"}
				for range maxQueued {
					in.offer(packet([]byte("x"), ip("203.0.113.200")))
				}
			}
			in.offer(packet(datagram(2), b.Address))
			workOff(t, in, 1, exported)
			device.credit, in.Flows.states[key].credit = deviceBurst, deviceBurst
			in.offer(packet(datagram(3), b.Address))
			workOff(t, in, 1, exported)
			r := in.Flows.states[key].report
			drops := in.control.Health.drops
			if cause == "nothing refused" {
				if r.Datagrams != 3 || r.Packets+r.Flows != 0 || len(drops) != 0 {
					t.Errorf("%s, %s: %+v, drops %v", name, cause, r, drops)
				}
				continue
			}
			if r.Datagrams != 2 || drops[want] != 1 || len(drops) != 1 {
				t.Fatalf("%s, %s: %d decoded, drops %v", name, cause, r.Datagrams, drops)
			}
			if r.Packets != 0 || r.Flows != 0 {
				t.Errorf("%s, %s: one datagram refused and counted as %s, and also reported as %d packets and %d records lost on the way",
					name, cause, want.Reason, r.Packets, r.Flows)
			}
			// What is lost on the way after that is still counted.
			in.offer(packet(datagram(6), b.Address))
			workOff(t, in, 1, exported)
			if r = in.Flows.states[key].report; r.Packets+r.Flows != 2 {
				t.Errorf("%s, %s: two datagrams lost on the way, %d packets and %d records reported", name, cause, r.Packets, r.Flows)
			}
		}
	}
}
