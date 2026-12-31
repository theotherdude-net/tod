package collect

import (
	"bytes"
	"encoding/binary"
	"errors"
	"net/netip"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/netsampler/goflow2/v2/decoders/netflow"
	"github.com/netsampler/goflow2/v2/decoders/netflowlegacy"
	"github.com/netsampler/goflow2/v2/decoders/sflow"
)

const (
	flowTemplates      = 256              // per exporter
	flowTemplateFields = 128              // per template
	flowTemplateAge    = 60 * time.Minute // since the exporter last sent it
	flowFieldBudget    = 1 << 20          // template fields held by the whole process
	flowSequences      = 64               // sequence counters per exporter
	flowRefusals       = 16               // runs of refused datagrams remembered per sequence counter
	flowApp            = 64               // bytes of an exporter's application name that are kept
)

// Flow is one record as the exporter sent it. Bytes and packets are not scaled.
type Flow struct {
	First, Last      time.Time // zero when the exporter gave no usable time
	InIf, OutIf      uint32
	Src, Dst         netip.Addr
	Proto            uint8
	SrcPort, DstPort uint16
	Bytes, Packets   uint64
	App, AppSource   string  // AppSource is "exporter", "port" or empty
	Rate             float64 // packets seen per packet sampled. Zero means no rate to scale by.
	RateSource       string  // "exporter", "operator", "unsampled" when the exporter states one in one or none, or empty
}

// Skipped says what a datagram did not yield. Reason covers the whole datagram.
type Skipped struct {
	Reason           string // "version" or "invalid"
	AwaitingTemplate int    // data sets that arrived before their template
	Unusable         int    // records without an IP source and destination
	MissingPackets   uint64 // export packets the sequence shows were lost (v9, sFlow)
	MissingFlows     uint64 // flow records the sequence shows were lost (v5, IPFIX)
}

// Exporter is the decoding state of one device on one listener. Template IDs
// repeat across exporters with different fields, so a store is never shared.
type Exporter struct {
	// OperatorRate applies when the exporter does not state its sampling rate.
	OperatorRate float64

	mu        sync.Mutex
	templates templates
	rates     map[uint32]float64 // by source ID or observation domain
	sequences map[sequenceKey]*sequence
}

func NewExporter(operatorRate float64) *Exporter {
	return &Exporter{OperatorRate: operatorRate, templates: templates{held: map[uint64]template{}},
		rates: map[uint32]float64{}, sequences: map[sequenceKey]*sequence{}}
}

// Close returns the exporter's templates to the process budget.
func (e *Exporter) Close() {
	e.mu.Lock()
	defer e.mu.Unlock()
	for key := range e.templates.held {
		e.templates.drop(key)
	}
}

var (
	flowFields atomic.Int64 // template fields held by every exporter
	flowPanics atomic.Int64 // decoder faults that were contained
)

type template struct {
	record any
	fields int
	added  time.Time
}

// templates bounds what one exporter can make the collector remember.
type templates struct {
	held map[uint64]template
	now  time.Time
}

func templateKey(version uint16, domain uint32, id uint16) uint64 {
	return uint64(version)<<48 | uint64(domain)<<16 | uint64(id)
}

func (t *templates) drop(key uint64) {
	if old, ok := t.held[key]; ok {
		flowFields.Add(-int64(old.fields))
		delete(t.held, key)
	}
}

// usable refuses a template that could make a few bytes of data decode into
// many values: every field must take at least one byte of each record.
func usable(lists ...[]netflow.Field) (int, bool) {
	n := 0
	for _, list := range lists {
		for _, f := range list {
			if f.Length == 0 {
				return 0, false
			}
		}
		n += len(list)
	}
	return n, n > 0 && n <= flowTemplateFields
}

func (t *templates) AddTemplate(version uint16, domain uint32, id uint16, record any) error {
	key := templateKey(version, domain, id)
	t.drop(key)
	var n int
	var ok bool
	switch r := record.(type) {
	case netflow.TemplateRecord:
		n, ok = usable(r.Fields)
	case netflow.NFv9OptionsTemplateRecord:
		n, ok = usable(r.Scopes, r.Options)
	case netflow.IPFIXOptionsTemplateRecord:
		n, ok = usable(r.Scopes, r.Options)
	}
	// A refused or withdrawn template leaves its data counted as awaiting.
	if !ok {
		return nil
	}
	if len(t.held) >= flowTemplates {
		for k, old := range t.held {
			if t.now.Sub(old.added) >= flowTemplateAge {
				t.drop(k)
			}
		}
	}
	if len(t.held) >= flowTemplates || flowFields.Load()+int64(n) > flowFieldBudget {
		return nil
	}
	flowFields.Add(int64(n))
	t.held[key] = template{record, n, t.now}
	return nil
}

func (t *templates) GetTemplate(version uint16, domain uint32, id uint16) (any, error) {
	key := templateKey(version, domain, id)
	found, ok := t.held[key]
	if ok && t.now.Sub(found.added) >= flowTemplateAge {
		t.drop(key)
		ok = false
	}
	if !ok {
		return nil, netflow.ErrorTemplateNotFound
	}
	return found.record, nil
}

func (t *templates) RemoveTemplate(version uint16, domain uint32, id uint16) (any, error) {
	found, err := t.GetTemplate(version, domain, id)
	t.drop(templateKey(version, domain, id))
	return found, err
}

func (t *templates) GetTemplates() netflow.FlowBaseTemplateSet {
	all := make(netflow.FlowBaseTemplateSet, len(t.held))
	for key, found := range t.held {
		all[key] = found.record
	}
	return all
}

type sequenceKey struct {
	version uint16
	domain  uint32
}

type sequence struct {
	next    uint32
	known   bool      // false when the next number cannot be predicted
	refused []refusal // in order, the last one alone may be open
}

// refusal is a run of sequence numbers whose datagrams arrived and were not read.
type refusal struct {
	from, to uint32 // to is the number after the run
	open     bool   // its last datagram did not say how much it held, so the run lasts until the next one read
}

// ours returns how much of a gap of this size, starting at next, was refused here.
func (s *sequence) ours(gap uint32) uint32 {
	var covered uint32
	for _, r := range s.refused {
		from, to := r.from-s.next, r.to-s.next
		if from >= 1<<31 {
			from = 0
		}
		if r.open || to > gap {
			to = gap
		}
		if to > from {
			covered += to - from
		}
	}
	return min(covered, gap)
}

func (e *Exporter) sequence(version uint16, domain uint32) *sequence {
	key := sequenceKey{version, domain}
	s := e.sequences[key]
	if s == nil && len(e.sequences) < flowSequences {
		s = &sequence{}
		e.sequences[key] = s
	}
	return s
}

// Refused notes, from its header alone, a datagram that arrived and will not
// be decoded. Its place in the sequence is then not counted as lost on the way:
// whoever refused it counts it, once. NetFlow v5 states its records, NetFlow v9
// and sFlow count datagrams. IPFIX does not say, so nothing is counted between
// a refused datagram and the next one read.
func (e *Exporter) Refused(b []byte) {
	var version uint16
	var domain, seq, step uint32
	sized := true
	switch {
	case len(b) >= 24 && binary.BigEndian.Uint16(b) == 5:
		version, seq, domain = 5, binary.BigEndian.Uint32(b[16:]), uint32(b[20])<<8|uint32(b[21])
		if step = uint32(binary.BigEndian.Uint16(b[2:])); step == 0 || step > 30 {
			return
		}
	case len(b) >= 20 && binary.BigEndian.Uint16(b) == 9:
		version, seq, domain, step = 9, binary.BigEndian.Uint32(b[12:]), binary.BigEndian.Uint32(b[16:]), 1
	case len(b) >= 16 && binary.BigEndian.Uint16(b) == 10:
		version, seq, domain, sized = 10, binary.BigEndian.Uint32(b[8:]), binary.BigEndian.Uint32(b[12:]), false
	case len(b) >= 8 && binary.BigEndian.Uint32(b) == 5:
		at := 12 // after an IPv4 agent address
		if binary.BigEndian.Uint32(b[4:]) == 2 {
			at = 24
		}
		if len(b) < at+8 {
			return
		}
		version, domain, seq, step = 5, binary.BigEndian.Uint32(b[at:]), binary.BigEndian.Uint32(b[at+4:]), 1
	default:
		return
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	s := e.sequence(version, domain)
	if s == nil {
		return
	}
	to := seq + step
	if n := len(s.refused); n > 0 {
		// One run grows while its datagrams follow each other. Past the bound the
		// last run takes in the rest, and what was lost on the way inside it goes uncounted.
		if last := &s.refused[n-1]; last.open || n == flowRefusals || int32(seq-last.to) <= 0 {
			if int32(to-last.to) > 0 {
				last.to = to
			}
			return
		}
	}
	s.refused = append(s.refused, refusal{seq, to, !sized})
}

// missing returns how far seq is ahead of what the last datagram predicted,
// less what was refused here, then predicts the next one. A number that goes backwards is a restart or a
// reordered datagram and counts nothing.
func (e *Exporter) missing(version uint16, domain, seq, step uint32, predictable bool) uint64 {
	s := e.sequence(version, domain)
	if s == nil {
		return 0
	}
	var lost uint64
	gap := seq - s.next
	if s.known && gap != 0 && gap < 1<<31 {
		lost = uint64(gap - s.ours(gap))
	}
	if s.known && gap >= 1<<31 {
		s.refused = nil
	}
	s.next, s.known = seq+step, predictable
	// A run this datagram is past has been taken out of its gap, or was never a gap.
	kept := s.refused[:0]
	for _, r := range s.refused {
		if (r.open && int32(r.from-s.next) >= 0) || (!r.open && int32(r.to-s.next) > 0) {
			kept = append(kept, r)
		}
	}
	s.refused = kept
	return lost
}

// DecodeFlows reads one export datagram. It keeps nothing from b.
func DecodeFlows(e *Exporter, b []byte, received time.Time) (flows []Flow, skipped Skipped) {
	e.mu.Lock()
	defer e.mu.Unlock()
	// The decoders are bounded below, but a fault in them must not stop the collector.
	defer func() {
		if recover() != nil {
			flowPanics.Add(1)
			flows, skipped = nil, Skipped{Reason: "invalid"}
		}
	}()
	e.templates.now = received
	switch {
	case len(b) < 4:
		return nil, Skipped{Reason: "invalid"}
	case binary.BigEndian.Uint16(b) == 5:
		return e.legacy(b)
	case binary.BigEndian.Uint16(b) == 9, binary.BigEndian.Uint16(b) == 10:
		return e.templated(b)
	case binary.BigEndian.Uint32(b) == 5:
		return e.sampled(b, received)
	}
	return nil, Skipped{Reason: "version"}
}

// rated gives each flow without its own statement the datagram's rate. A stated
// one in one is recorded as what the exporter said and scales nothing.
func (e *Exporter) rated(flows []Flow, rate float64) {
	source := "exporter"
	switch {
	case rate == 1:
		rate, source = 0, "unsampled"
	case rate <= 0:
		rate, source = e.OperatorRate, "operator"
		if rate <= 0 {
			return
		}
	}
	for i := range flows {
		if flows[i].RateSource == "" {
			flows[i].Rate, flows[i].RateSource = rate, source
		}
	}
}

// uptimeAt places a flow time given in milliseconds of exporter uptime.
func uptimeAt(export time.Time, uptime, at uint32) time.Time {
	return export.Add(-time.Duration(int32(uptime-at)) * time.Millisecond)
}

func (e *Exporter) legacy(b []byte) ([]Flow, Skipped) {
	const header, record, most = 24, 48, 30
	count := int(binary.BigEndian.Uint16(b[2:]))
	if len(b) < header || count == 0 || count > most || len(b) < header+count*record {
		return nil, Skipped{Reason: "invalid"}
	}
	var p netflowlegacy.PacketNetFlowV5
	if netflowlegacy.DecodeMessageVersion(bytes.NewBuffer(b), &p) != nil {
		return nil, Skipped{Reason: "invalid"}
	}
	var skipped Skipped
	domain := uint32(p.EngineType)<<8 | uint32(p.EngineId)
	skipped.MissingFlows = e.missing(5, domain, p.FlowSequence, uint32(count), true)
	export := time.Unix(int64(p.UnixSecs), int64(p.UnixNSecs)).UTC()
	flows := make([]Flow, 0, count)
	for _, r := range p.Records[:count] {
		f := Flow{First: uptimeAt(export, p.SysUptime, r.First), Last: uptimeAt(export, p.SysUptime, r.Last),
			InIf: uint32(r.Input), OutIf: uint32(r.Output),
			Src: v4(uint32(r.SrcAddr)), Dst: v4(uint32(r.DstAddr)), Proto: r.Proto,
			SrcPort: r.SrcPort, DstPort: r.DstPort, Bytes: uint64(r.DOctets), Packets: uint64(r.DPkts)}
		f.App, f.AppSource = portApp(f.Proto, f.SrcPort, f.DstPort)
		flows = append(flows, f)
	}
	// The low 14 bits are the interval. Zero is sent by exporters that sample
	// and by those that do not, so it says nothing.
	e.rated(flows, float64(p.SamplingInterval&0x3fff))
	return flows, skipped
}

func v4(a uint32) netip.Addr {
	return netip.AddrFrom4([4]byte{byte(a >> 24), byte(a >> 16), byte(a >> 8), byte(a)})
}

// shaped checks the set and template lengths of a v9 or IPFIX message before
// the decoder allocates from them.
func shaped(b []byte) bool {
	version, at, end := binary.BigEndian.Uint16(b), 20, len(b)
	if version == 10 {
		at = 16
		if len(b) < at || int(binary.BigEndian.Uint16(b[2:])) > len(b) || int(binary.BigEndian.Uint16(b[2:])) < at {
			return false
		}
		end = int(binary.BigEndian.Uint16(b[2:]))
	}
	if len(b) < at {
		return false
	}
	for end-at >= 4 {
		id, size := binary.BigEndian.Uint16(b[at:]), int(binary.BigEndian.Uint16(b[at+2:]))
		if size < 4 || at+size > end {
			return false
		}
		set := b[at+4 : at+size]
		at += size
		if id >= 4 {
			continue
		}
		// Walk each template record so no field count exceeds the bytes that follow it.
		for len(set) >= 4 {
			head, fields, bytes := 4, int(binary.BigEndian.Uint16(set[2:])), 0
			if id == 1 || id == 3 {
				if head = 6; len(set) < head {
					return false
				}
			}
			if id == 1 { // v9 options: scope and option lengths are in bytes
				bytes = fields + int(binary.BigEndian.Uint16(set[4:]))
			} else {
				for i, rest := 0, set[min(head, len(set)):]; i < fields; i++ {
					size := 4
					if len(rest) >= 4 && rest[0]&0x80 != 0 && version == 10 {
						size = 8 // enterprise number follows
					}
					if len(rest) < size {
						return false
					}
					rest, bytes = rest[size:], bytes+size
				}
			}
			if head+bytes > len(set) {
				return false
			}
			set = set[head+bytes:]
		}
	}
	return true
}

func number(v any) uint64 {
	b, _ := v.([]byte)
	if len(b) > 8 {
		b = b[len(b)-8:]
	}
	var n uint64
	for _, c := range b {
		n = n<<8 | uint64(c)
	}
	return n
}

func address(v any) (netip.Addr, bool) {
	b, _ := v.([]byte)
	a, ok := netip.AddrFromSlice(b)
	return a.Unmap(), ok
}

func (e *Exporter) templated(b []byte) ([]Flow, Skipped) {
	if !shaped(b) {
		return nil, Skipped{Reason: "invalid"}
	}
	var v9 netflow.NFv9Packet
	var ipfix netflow.IPFIXPacket
	err := netflow.DecodeMessageVersion(bytes.NewBuffer(b), &e.templates, &v9, &ipfix)
	if err != nil && !errors.Is(err, netflow.ErrorTemplateNotFound) {
		return nil, Skipped{Reason: "invalid"}
	}
	version, sets, domain, seq := uint16(9), v9.FlowSets, v9.SourceId, v9.SequenceNumber
	export := time.Unix(int64(v9.UnixSeconds), 0).UTC()
	if ipfix.Version == 10 {
		version, sets, domain, seq = 10, ipfix.FlowSets, ipfix.ObservationDomainId, ipfix.SequenceNumber
		export = time.Unix(int64(ipfix.ExportTime), 0).UTC()
	}
	var skipped Skipped
	var flows []Flow
	records := 0
	for _, set := range sets {
		switch s := set.(type) {
		case netflow.RawFlowSet:
			skipped.AwaitingTemplate++
		case netflow.OptionsDataFlowSet:
			records += len(s.Records)
			for _, r := range s.Records {
				if rate := sampling(r.OptionsValues); rate > 0 {
					e.rates[domain] = rate
				}
			}
		case netflow.DataFlowSet:
			records += len(s.Records)
			for _, r := range s.Records {
				if f, ok := flowOf(r.Values, version, export, v9.SystemUptime); ok {
					flows = append(flows, f)
				} else {
					skipped.Unusable++
				}
			}
		}
	}
	if version == 9 {
		skipped.MissingPackets = e.missing(9, domain, seq, 1, true)
	} else {
		// IPFIX counts data records. A set without its template hides how many it held.
		skipped.MissingFlows = e.missing(10, domain, seq, uint32(records), skipped.AwaitingTemplate == 0)
	}
	if len(e.rates) > flowSequences {
		clear(e.rates)
	}
	e.rated(flows, e.rates[domain])
	return flows, skipped
}

// sampling reads the rate from options data: fields 34 and 50 are packets per
// sample, 305 with 306 are packets sampled and packets skipped.
func sampling(values []netflow.DataField) float64 {
	var interval, taken, space float64
	for _, v := range values {
		if v.PenProvided {
			continue
		}
		switch v.Type {
		case 34, 50:
			interval = float64(number(v.Value))
		case 305:
			taken = float64(number(v.Value))
		case 306:
			space = float64(number(v.Value))
		}
	}
	if taken > 0 {
		return (taken + space) / taken
	}
	return interval
}

func flowOf(values []netflow.DataField, version uint16, export time.Time, uptime uint32) (Flow, bool) {
	var f Flow
	var first, last, boot uint64
	var relative, src, dst, name bool
	var sampled []netflow.DataField // RouterOS states its sampling in every record, not in options data
	at := func(v any, unit time.Duration) time.Time {
		return time.Unix(0, 0).Add(time.Duration(number(v)) * unit).UTC()
	}
	for _, v := range values {
		if v.PenProvided || v.Value == nil {
			continue
		}
		switch v.Type {
		case 1:
			f.Bytes = number(v.Value)
		case 2:
			f.Packets = number(v.Value)
		case 85:
			if f.Bytes == 0 {
				f.Bytes = number(v.Value)
			}
		case 86:
			if f.Packets == 0 {
				f.Packets = number(v.Value)
			}
		case 4:
			f.Proto = uint8(number(v.Value))
		case 7:
			f.SrcPort = uint16(number(v.Value))
		case 11:
			f.DstPort = uint16(number(v.Value))
		case 8, 27:
			f.Src, src = address(v.Value)
		case 12, 28:
			f.Dst, dst = address(v.Value)
		case 10:
			f.InIf = uint32(number(v.Value))
		case 14:
			f.OutIf = uint32(number(v.Value))
		case 22:
			first, relative = number(v.Value), true
		case 21:
			last, relative = number(v.Value), true
		case 160:
			boot = number(v.Value)
		case 150:
			f.First = at(v.Value, time.Second)
		case 151:
			f.Last = at(v.Value, time.Second)
		case 152:
			f.First = at(v.Value, time.Millisecond)
		case 153:
			f.Last = at(v.Value, time.Millisecond)
		case 34, 50, 305, 306:
			sampled = append(sampled, v)
		case 95:
			if !name {
				f.App, f.AppSource = appID(v.Value), "exporter"
			}
		case 96:
			if text := printable(v.Value); text != "" {
				f.App, f.AppSource, name = text, "exporter", true
			}
		}
	}
	if relative && f.First.IsZero() && f.Last.IsZero() {
		switch {
		case version == 9:
			f.First, f.Last = uptimeAt(export, uptime, uint32(first)), uptimeAt(export, uptime, uint32(last))
		case boot != 0:
			start := time.UnixMilli(int64(boot)).UTC()
			f.First, f.Last = start.Add(time.Duration(first)*time.Millisecond), start.Add(time.Duration(last)*time.Millisecond)
		}
	}
	// RouterOS sends none, and others one in one, when sampling is off. Neither scales anything.
	if rate := sampling(sampled); rate > 1 {
		f.Rate, f.RateSource = rate, "exporter"
	} else if len(sampled) > 0 {
		f.RateSource = "unsampled"
	}
	if f.AppSource == "" {
		f.App, f.AppSource = portApp(f.Proto, f.SrcPort, f.DstPort)
	}
	return f, src && dst
}

// appID renders field 95 as classification engine and selector.
func appID(v any) string {
	b, _ := v.([]byte)
	if len(b) < 2 {
		return ""
	}
	return strconv.Itoa(int(b[0])) + ":" + strconv.FormatUint(number(b[1:]), 10)
}

func printable(v any) string {
	b, _ := v.([]byte)
	out := make([]byte, 0, min(len(b), flowApp))
	for _, c := range b {
		if c == 0 || len(out) == flowApp {
			break
		}
		if c < 0x20 || c > 0x7e {
			c = '?'
		}
		out = append(out, c)
	}
	return string(bytes.TrimSpace(out))
}

var portApps = map[uint32]string{
	6<<16 | 20: "ftp", 6<<16 | 21: "ftp", 6<<16 | 22: "ssh", 6<<16 | 23: "telnet", 6<<16 | 25: "smtp",
	6<<16 | 53: "dns", 17<<16 | 53: "dns", 17<<16 | 67: "dhcp", 17<<16 | 68: "dhcp", 6<<16 | 80: "http",
	6<<16 | 110: "pop3", 17<<16 | 123: "ntp", 6<<16 | 143: "imap", 17<<16 | 161: "snmp", 17<<16 | 162: "snmp",
	6<<16 | 179: "bgp", 6<<16 | 443: "https", 17<<16 | 443: "quic", 6<<16 | 445: "smb", 6<<16 | 465: "smtp",
	17<<16 | 500: "ipsec", 17<<16 | 514: "syslog", 6<<16 | 587: "smtp", 6<<16 | 853: "dns", 6<<16 | 993: "imap",
	6<<16 | 995: "pop3", 17<<16 | 1194: "openvpn", 6<<16 | 1723: "pptp", 17<<16 | 1812: "radius",
	17<<16 | 1813: "radius", 6<<16 | 3306: "mysql", 6<<16 | 3389: "rdp", 17<<16 | 4500: "ipsec",
	6<<16 | 5060: "sip", 17<<16 | 5060: "sip", 6<<16 | 5432: "postgresql", 6<<16 | 8291: "winbox",
	6<<16 | 8728: "routeros-api", 6<<16 | 8729: "routeros-api", 17<<16 | 51820: "wireguard",
}

// portApp guesses from a well-known port. The answer is labelled as a guess.
func portApp(proto uint8, a, b uint16) (string, string) {
	for _, port := range [2]uint16{min(a, b), max(a, b)} {
		if name := portApps[uint32(proto)<<16|uint32(port)]; name != "" {
			return name, "port"
		}
	}
	return "", ""
}

// sampleShaped checks the one record count the sFlow decoder allocates from
// without a limit: an expanded flow sample.
func sampleShaped(b []byte) bool {
	at := 8
	if len(b) < at {
		return false
	}
	switch binary.BigEndian.Uint32(b[4:]) {
	case 1:
		at += 4
	case 2:
		at += 16
	default:
		return false
	}
	at += 16 // sub-agent, sequence, uptime, sample count
	if len(b) < at {
		return false
	}
	for len(b)-at >= 8 {
		format, size := binary.BigEndian.Uint32(b[at:]), int(binary.BigEndian.Uint32(b[at+4:]))
		at += 8
		if size < 0 || size > len(b)-at {
			return true // the decoder stops at a sample that does not fit
		}
		if format == sflow.SAMPLE_FORMAT_EXPANDED_FLOW {
			if size < 44 || int(binary.BigEndian.Uint32(b[at+40:])) > (size-44)/8 {
				return false
			}
		}
		at += size
	}
	return true
}

func (e *Exporter) sampled(b []byte, received time.Time) ([]Flow, Skipped) {
	if !sampleShaped(b) {
		return nil, Skipped{Reason: "invalid"}
	}
	var p sflow.Packet
	if sflow.DecodeMessageVersion(bytes.NewBuffer(b), &p) != nil {
		return nil, Skipped{Reason: "invalid"}
	}
	var skipped Skipped
	skipped.MissingPackets = e.missing(5, p.SubAgentId, p.SequenceNumber, 1, true)
	var flows []Flow
	add := func(rate, in, out uint32, records []sflow.FlowRecord) {
		f, ok := sampleOf(records)
		if !ok {
			skipped.Unusable++
			return
		}
		f.First, f.Last, f.InIf, f.OutIf = received, received, in, out
		if rate > 1 {
			f.Rate, f.RateSource = float64(rate), "exporter"
		} else if rate == 1 {
			f.RateSource = "unsampled"
		}
		f.App, f.AppSource = portApp(f.Proto, f.SrcPort, f.DstPort)
		flows = append(flows, f)
	}
	// The top two bits of a compact interface say it is not a single port.
	port := func(v uint32) uint32 {
		if v>>30 != 0 {
			return 0
		}
		return v
	}
	single := func(format, v uint32) uint32 {
		if format != 0 {
			return 0
		}
		return v
	}
	for _, sample := range p.Samples {
		switch s := sample.(type) {
		case sflow.FlowSample:
			add(s.SamplingRate, port(s.Input), port(s.Output), s.Records)
		case sflow.ExpandedFlowSample:
			add(s.SamplingRate, single(s.InputIfFormat, s.InputIfValue), single(s.OutputIfFormat, s.OutputIfValue), s.Records)
		}
	}
	e.rated(flows, 0)
	return flows, skipped
}

// sampleOf turns one sampled packet into a flow of one packet.
func sampleOf(records []sflow.FlowRecord) (Flow, bool) {
	for _, r := range records {
		switch d := r.Data.(type) {
		case sflow.SampledIPv4:
			return sampledIP(d.SampledIPBase)
		case sflow.SampledIPv6:
			return sampledIP(d.SampledIPBase)
		case sflow.SampledHeader:
			if d.Protocol != 1 { // Ethernet
				continue
			}
			if f, ok := frame(d.HeaderData); ok {
				f.Bytes, f.Packets = uint64(d.FrameLength), 1
				return f, true
			}
		}
	}
	return Flow{}, false
}

func sampledIP(d sflow.SampledIPBase) (Flow, bool) {
	src, ok1 := netip.AddrFromSlice(d.SrcIP)
	dst, ok2 := netip.AddrFromSlice(d.DstIP)
	return Flow{Src: src.Unmap(), Dst: dst.Unmap(), Proto: uint8(d.Protocol), SrcPort: uint16(d.SrcPort),
		DstPort: uint16(d.DstPort), Bytes: uint64(d.Length), Packets: 1}, ok1 && ok2
}

// frame reads addresses, protocol and ports from the start of an Ethernet frame.
func frame(b []byte) (Flow, bool) {
	if len(b) < 14 {
		return Flow{}, false
	}
	kind, b := binary.BigEndian.Uint16(b[12:]), b[14:]
	for tags := 0; (kind == 0x8100 || kind == 0x88a8) && tags < 2 && len(b) >= 4; tags++ {
		kind, b = binary.BigEndian.Uint16(b[2:]), b[4:]
	}
	var f Flow
	switch {
	case kind == 0x0800 && len(b) >= 20 && b[0]>>4 == 4:
		header := int(b[0]&0xf) * 4
		if header < 20 || len(b) < header {
			return Flow{}, false
		}
		f.Proto, f.Src, f.Dst = b[9], netip.AddrFrom4([4]byte(b[12:16])), netip.AddrFrom4([4]byte(b[16:20]))
		if binary.BigEndian.Uint16(b[6:])&0x1fff != 0 { // a later fragment has no ports
			return f, true
		}
		b = b[header:]
	case kind == 0x86dd && len(b) >= 40 && b[0]>>4 == 6:
		f.Proto, f.Src, f.Dst = b[6], netip.AddrFrom16([16]byte(b[8:24])), netip.AddrFrom16([16]byte(b[24:40]))
		b = b[40:]
	default:
		return Flow{}, false
	}
	if (f.Proto == 6 || f.Proto == 17 || f.Proto == 132) && len(b) >= 4 {
		f.SrcPort, f.DstPort = binary.BigEndian.Uint16(b), binary.BigEndian.Uint16(b[2:])
	}
	return f, true
}
