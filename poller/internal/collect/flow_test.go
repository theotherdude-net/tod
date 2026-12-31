package collect

import (
	"bufio"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"net/netip"
	"os"
	"runtime"
	"slices"
	"testing"
	"time"
)

// pack appends big-endian values: integers by their width, byte slices as they are.
func pack(parts ...any) []byte {
	var b []byte
	for _, p := range parts {
		switch v := p.(type) {
		case uint8:
			b = append(b, v)
		case uint16:
			b = binary.BigEndian.AppendUint16(b, v)
		case uint32:
			b = binary.BigEndian.AppendUint32(b, v)
		case uint64:
			b = binary.BigEndian.AppendUint64(b, v)
		case []byte:
			b = append(b, v...)
		case netip.Addr:
			b = append(b, v.AsSlice()...)
		default:
			panic("pack: unsupported value")
		}
	}
	return b
}

func ip(s string) netip.Addr { return netip.MustParseAddr(s) }

var exported = time.Date(2026, 12, 24, 18, 0, 0, 0, time.UTC)

type v5flow struct {
	src, dst       string
	in, out        uint16
	packets, bytes uint32
	first, last    uint32
	sport, dport   uint16
	proto          uint8
}

func v5(seq uint32, uptime uint32, sampling uint16, flows ...v5flow) []byte {
	b := pack(uint16(5), uint16(len(flows)), uptime, uint32(exported.Unix()), uint32(0), seq, uint8(0), uint8(0), sampling)
	for _, f := range flows {
		b = append(b, pack(ip(f.src), ip(f.dst), uint32(0), f.in, f.out, f.packets, f.bytes, f.first, f.last,
			f.sport, f.dport, uint8(0), uint8(0), f.proto, uint8(0), uint32(0), uint32(0))...)
	}
	return b
}

type field struct{ id, size uint16 }

// set wraps a v9 or IPFIX set and pads it to four bytes.
func set(id uint16, body []byte) []byte {
	for len(body)%4 != 0 {
		body = append(body, 0)
	}
	return pack(id, uint16(len(body)+4), body)
}

func templateSet(setID, id uint16, fields ...field) []byte {
	body := pack(id, uint16(len(fields)))
	for _, f := range fields {
		body = append(body, pack(f.id, f.size)...)
	}
	return set(setID, body)
}

func v9(seq, source uint32, sets ...[]byte) []byte {
	b := pack(uint16(9), uint16(len(sets)), uint32(600_000), uint32(exported.Unix()), seq, source)
	for _, s := range sets {
		b = append(b, s...)
	}
	return b
}

func ipfix(seq, domain uint32, sets ...[]byte) []byte {
	var body []byte
	for _, s := range sets {
		body = append(body, s...)
	}
	return pack(uint16(10), uint16(16+len(body)), uint32(exported.Unix()), seq, domain, body)
}

// The fields RouterOS and most exporters send for an IPv4 flow.
var basic = []field{{8, 4}, {12, 4}, {10, 4}, {14, 4}, {2, 4}, {1, 4}, {22, 4}, {21, 4}, {7, 2}, {11, 2}, {4, 1}}

func basicRecord(src, dst string, bytes uint32, sport, dport uint16, proto uint8) []byte {
	return pack(ip(src), ip(dst), uint32(3), uint32(4), uint32(10), bytes, uint32(540_000), uint32(599_000), sport, dport, proto)
}

func TestDecodeFlowsV5(t *testing.T) {
	e := NewExporter(0)
	flows, skipped := DecodeFlows(e, v5(100, 600_000, 0,
		v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6},
		v5flow{"198.51.100.20", "192.0.2.10", 4, 3, 2, 120, 598_000, 598_500, 40000, 50000, 17}), exported)
	if skipped != (Skipped{}) || len(flows) != 2 {
		t.Fatalf("flows %d skipped %+v", len(flows), skipped)
	}
	want := Flow{First: exported.Add(-60 * time.Second), Last: exported.Add(-time.Second), InIf: 3, OutIf: 4,
		Src: ip("192.0.2.10"), Dst: ip("198.51.100.20"), Proto: 6, SrcPort: 51000, DstPort: 443,
		Bytes: 1500, Packets: 10, App: "https", AppSource: "port"}
	if flows[0] != want {
		t.Errorf("got  %+v\nwant %+v", flows[0], want)
	}
	if flows[1].App != "" || flows[1].AppSource != "" || flows[1].Rate != 0 || flows[1].RateSource != "" {
		t.Errorf("no application or rate is known: %+v", flows[1])
	}
}

func TestDecodeFlowsV5Rate(t *testing.T) {
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 1, 2, 1, 2, 6}
	for name, c := range map[string]struct {
		operator float64
		header   uint16
		rate     float64
		source   string
	}{
		"header states it":               {0, 1<<14 | 100, 100, "exporter"},
		"header wins over the operator":  {50, 1<<14 | 100, 100, "exporter"},
		"operator fills a silent header": {50, 0, 50, "operator"},
		"nobody knows":                   {0, 0, 0, ""},
	} {
		flows, _ := DecodeFlows(NewExporter(c.operator), v5(1, 10, c.header, one), exported)
		if len(flows) != 1 || flows[0].Rate != c.rate || flows[0].RateSource != c.source {
			t.Errorf("%s: %+v", name, flows)
		}
	}
}

func TestDecodeFlowsTemplateAfterData(t *testing.T) {
	e := NewExporter(0)
	data := set(256, basicRecord("192.0.2.10", "198.51.100.20", 1500, 51000, 443, 6))
	flows, skipped := DecodeFlows(e, v9(1, 7, data), exported)
	if len(flows) != 0 || skipped.AwaitingTemplate != 1 || skipped.Reason != "" {
		t.Fatalf("data before its template waits: flows %d skipped %+v", len(flows), skipped)
	}
	flows, skipped = DecodeFlows(e, v9(2, 7, templateSet(0, 256, basic...), data), exported)
	if len(flows) != 1 || skipped != (Skipped{}) {
		t.Fatalf("flows %d skipped %+v", len(flows), skipped)
	}
	f := flows[0]
	if f.Src != ip("192.0.2.10") || f.Dst != ip("198.51.100.20") || f.Bytes != 1500 || f.Packets != 10 || f.InIf != 3 ||
		f.OutIf != 4 || f.SrcPort != 51000 || f.DstPort != 443 || f.Proto != 6 || f.App != "https" ||
		!f.First.Equal(exported.Add(-60*time.Second)) || !f.Last.Equal(exported.Add(-time.Second)) {
		t.Errorf("%+v", f)
	}
	// The same template ID under another source ID is a different template.
	if flows, skipped = DecodeFlows(e, v9(1, 8, data), exported); len(flows) != 0 || skipped.AwaitingTemplate != 1 {
		t.Errorf("source 8 never sent template 256: flows %d skipped %+v", len(flows), skipped)
	}
}

func TestDecodeFlowsExportersKeepTheirOwnTemplates(t *testing.T) {
	a, b := NewExporter(0), NewExporter(0)
	// Both use template 256 and source 0, with the address fields in the opposite order.
	swapped := append([]field{{12, 4}, {8, 4}}, basic[2:]...)
	DecodeFlows(a, v9(1, 0, templateSet(0, 256, basic...)), exported)
	DecodeFlows(b, v9(1, 0, templateSet(0, 256, swapped...)), exported)
	data := v9(2, 0, set(256, basicRecord("192.0.2.10", "198.51.100.20", 1500, 51000, 443, 6)))
	fa, _ := DecodeFlows(a, data, exported)
	fb, _ := DecodeFlows(b, data, exported)
	if len(fa) != 1 || len(fb) != 1 || fa[0].Src != ip("192.0.2.10") || fb[0].Src != ip("198.51.100.20") {
		t.Fatalf("a %+v\nb %+v", fa, fb)
	}
}

func TestDecodeFlowsIPFIX(t *testing.T) {
	e := NewExporter(0)
	first, last := exported.Add(-90*time.Second), exported.Add(-30*time.Second)
	fields := []field{{27, 16}, {28, 16}, {1, 8}, {2, 8}, {152, 8}, {153, 8}, {7, 2}, {11, 2}, {4, 1}, {10, 4}, {14, 4}, {96, 0xffff}}
	record := pack(ip("2001:db8::10"), ip("2001:db8:1::20"), uint64(5_000_000_000), uint64(4_000_000),
		uint64(first.UnixMilli()), uint64(last.UnixMilli()), uint16(51000), uint16(8443), uint8(6), uint32(1), uint32(2),
		uint8(10), []byte("video\x1b[2Jx"))
	flows, skipped := DecodeFlows(e, ipfix(0, 1, templateSet(2, 300, fields...), set(300, record)), exported)
	if len(flows) != 1 || skipped != (Skipped{}) {
		t.Fatalf("flows %d skipped %+v", len(flows), skipped)
	}
	want := Flow{First: first, Last: last, InIf: 1, OutIf: 2, Src: ip("2001:db8::10"), Dst: ip("2001:db8:1::20"),
		Proto: 6, SrcPort: 51000, DstPort: 8443, Bytes: 5_000_000_000, Packets: 4_000_000,
		App: "video?[2Jx", AppSource: "exporter"}
	if flows[0] != want {
		t.Errorf("got  %+v\nwant %+v", flows[0], want)
	}
	// A record without addresses is counted, not stored.
	DecodeFlows(e, ipfix(1, 1, templateSet(2, 301, field{1, 4}, field{2, 4})), exported)
	flows, skipped = DecodeFlows(e, ipfix(1, 1, set(301, pack(uint32(1), uint32(1)))), exported)
	if len(flows) != 0 || skipped.Unusable != 1 {
		t.Errorf("flows %d skipped %+v", len(flows), skipped)
	}
}

func TestDecodeFlowsOptionsRate(t *testing.T) {
	data := set(256, basicRecord("192.0.2.10", "198.51.100.20", 1500, 51000, 443, 6))
	rate := func(flows []Flow) (float64, string) {
		if len(flows) != 1 {
			t.Fatalf("flows %+v", flows)
		}
		return flows[0].Rate, flows[0].RateSource
	}
	// NetFlow v9: options template 257 with a 4-byte system scope and field 34.
	e := NewExporter(10)
	DecodeFlows(e, v9(1, 7, templateSet(0, 256, basic...)), exported)
	flows, _ := DecodeFlows(e, v9(2, 7, data), exported)
	if r, s := rate(flows); r != 10 || s != "operator" {
		t.Errorf("before the exporter says: %v %q", r, s)
	}
	options := set(1, pack(uint16(257), uint16(4), uint16(4), uint16(1), uint16(4), uint16(34), uint16(4)))
	flows, _ = DecodeFlows(e, v9(3, 7, options, set(257, pack(uint32(0), uint32(1000))), data), exported)
	if r, s := rate(flows); r != 1000 || s != "exporter" {
		t.Errorf("after field 34: %v %q", r, s)
	}
	if flows, _ = DecodeFlows(e, v9(1, 8, templateSet(0, 256, basic...), data), exported); flows[0].Rate != 10 {
		t.Errorf("another source ID has its own rate: %+v", flows[0])
	}

	// IPFIX: 305 packets sampled, then 306 packets skipped.
	e = NewExporter(0)
	options = set(3, pack(uint16(258), uint16(3), uint16(1), uint16(149), uint16(4), uint16(305), uint16(4), uint16(306), uint16(4)))
	flows, _ = DecodeFlows(e, ipfix(0, 1, templateSet(2, 256, basic...), options,
		set(258, pack(uint32(1), uint32(2), uint32(198))), data), exported)
	if r, s := rate(flows); r != 100 || s != "exporter" {
		t.Errorf("(2 + 198) / 2: %v %q", r, s)
	}
}

func TestDecodeFlowsCountsLostExports(t *testing.T) {
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 1, 2, 1, 2, 6}
	e := NewExporter(0)
	missing := func(b []byte) Skipped {
		_, skipped := DecodeFlows(e, b, exported)
		return skipped
	}
	// v5 numbers flows. 100 with two flows predicts 102.
	if s := missing(v5(100, 10, 0, one, one)); s != (Skipped{}) {
		t.Errorf("first datagram: %+v", s)
	}
	if s := missing(v5(102, 10, 0, one)); s != (Skipped{}) {
		t.Errorf("in order: %+v", s)
	}
	if s := missing(v5(110, 10, 0, one)); s.MissingFlows != 7 {
		t.Errorf("103 to 109 were lost: %+v", s)
	}
	if s := missing(v5(0, 10, 0, one)); s != (Skipped{}) {
		t.Errorf("a restart loses nothing: %+v", s)
	}
	if s := missing(v5(1, 10, 0, one)); s != (Skipped{}) {
		t.Errorf("after a restart: %+v", s)
	}

	// v9 numbers export packets, for each source ID.
	template := templateSet(0, 256, basic...)
	missing(v9(5, 7, template))
	missing(v9(9, 8, template))
	if s := missing(v9(6, 7, template)); s != (Skipped{}) {
		t.Errorf("in order: %+v", s)
	}
	if s := missing(v9(9, 7, template)); s.MissingPackets != 2 {
		t.Errorf("7 and 8 were lost: %+v", s)
	}
	if s := missing(v9(1, 7, template)); s != (Skipped{}) {
		t.Errorf("restart: %+v", s)
	}

	// IPFIX numbers data records.
	data := set(256, append(basicRecord("192.0.2.10", "198.51.100.20", 1, 1, 2, 6), basicRecord("192.0.2.11", "198.51.100.20", 1, 1, 2, 6)...))
	missing(ipfix(40, 1, templateSet(2, 256, basic...), data))
	if s := missing(ipfix(42, 1, data)); s != (Skipped{}) {
		t.Errorf("in order: %+v", s)
	}
	if s := missing(ipfix(50, 1, set(999, []byte{1, 2, 3, 4}))); s.MissingFlows != 6 || s.AwaitingTemplate != 1 {
		t.Errorf("44 to 49 were lost: %+v", s)
	}
	if s := missing(ipfix(70, 1, data)); s.MissingFlows != 0 {
		t.Errorf("the set without a template hid its record count, so nothing can be claimed: %+v", s)
	}
}

func sflowDatagram(seq uint32, samples ...[]byte) []byte {
	b := pack(uint32(5), uint32(1), ip("192.0.2.1"), uint32(0), seq, uint32(1000), uint32(len(samples)))
	for _, s := range samples {
		b = append(b, s...)
	}
	return b
}

func raw(frameLength uint32, header []byte) []byte {
	body := pack(uint32(1), frameLength, uint32(4), uint32(len(header)), header)
	for len(body)%4 != 0 {
		body = append(body, 0)
	}
	return pack(uint32(1), uint32(len(body)), body)
}

func flowSample(rate, in, out uint32, records ...[]byte) []byte {
	body := pack(uint32(1), uint32(3), rate, uint32(0), uint32(0), in, out, uint32(len(records)))
	for _, r := range records {
		body = append(body, r...)
	}
	return pack(uint32(1), uint32(len(body)), body)
}

func expandedSample(rate, in, out uint32, records ...[]byte) []byte {
	body := pack(uint32(1), uint32(0), uint32(3), rate, uint32(0), uint32(0), uint32(0), in, uint32(0), out, uint32(len(records)))
	for _, r := range records {
		body = append(body, r...)
	}
	return pack(uint32(3), uint32(len(body)), body)
}

func ethernet(kind uint16, payload []byte, tags ...uint16) []byte {
	b := make([]byte, 12)
	for _, tag := range tags {
		b = append(b, pack(uint16(0x8100), tag)...)
	}
	return append(append(b, pack(kind)...), payload...)
}

func ipv4(proto uint8, src, dst string, sport, dport uint16) []byte {
	return pack(uint8(0x45), uint8(0), uint16(40), uint32(0), uint8(64), proto, uint16(0), ip(src), ip(dst), sport, dport)
}

func TestDecodeFlowsSFlow(t *testing.T) {
	e := NewExporter(0)
	v6 := pack(uint32(0x60000000), uint16(20), uint8(17), uint8(64), ip("2001:db8::10"), ip("2001:db8:1::20"), uint16(5000), uint16(53))
	flows, skipped := DecodeFlows(e, sflowDatagram(1,
		flowSample(1000, 3, 4, raw(1514, ethernet(0x0800, ipv4(6, "192.0.2.10", "198.51.100.20", 51000, 443)))),
		expandedSample(500, 5, 6, raw(90, ethernet(0x86dd, v6, 100))),
		flowSample(1000, 3, 4, raw(60, ethernet(0x0806, make([]byte, 28)))),
	), exported)
	if len(flows) != 2 || skipped != (Skipped{Unusable: 1}) {
		t.Fatalf("flows %+v skipped %+v", flows, skipped)
	}
	want := Flow{First: exported, Last: exported, InIf: 3, OutIf: 4, Src: ip("192.0.2.10"), Dst: ip("198.51.100.20"),
		Proto: 6, SrcPort: 51000, DstPort: 443, Bytes: 1514, Packets: 1, App: "https", AppSource: "port",
		Rate: 1000, RateSource: "exporter"}
	if flows[0] != want {
		t.Errorf("got  %+v\nwant %+v", flows[0], want)
	}
	want = Flow{First: exported, Last: exported, InIf: 5, OutIf: 6, Src: ip("2001:db8::10"), Dst: ip("2001:db8:1::20"),
		Proto: 17, SrcPort: 5000, DstPort: 53, Bytes: 90, Packets: 1, App: "dns", AppSource: "port",
		Rate: 500, RateSource: "exporter"}
	if flows[1] != want {
		t.Errorf("got  %+v\nwant %+v", flows[1], want)
	}
	if _, skipped = DecodeFlows(e, sflowDatagram(4), exported); skipped.MissingPackets != 2 {
		t.Errorf("datagrams 2 and 3 were lost: %+v", skipped)
	}
}

func TestDecodeFlowsRefusesOtherVersions(t *testing.T) {
	e := NewExporter(0)
	for name, c := range map[string]struct {
		data []byte
		why  string
	}{
		"NetFlow v1":        {pack(uint16(1), uint16(1), make([]byte, 60)), "version"},
		"NetFlow v7":        {pack(uint16(7), uint16(1), make([]byte, 60)), "version"},
		"sFlow v4":          {pack(uint32(4), make([]byte, 60)), "version"},
		"three bytes":       {[]byte{0, 5, 0}, "invalid"},
		"v5 short of count": {v5(1, 1, 0, v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 1, 2, 1, 2, 6})[:60], "invalid"},
		"v5 count of zero":  {pack(uint16(5), uint16(0), make([]byte, 20)), "invalid"},
	} {
		if flows, skipped := DecodeFlows(e, c.data, exported); flows != nil || skipped.Reason != c.why {
			t.Errorf("%s: flows %v skipped %+v", name, flows, skipped)
		}
	}
}

// allocated returns the bytes allocated while f runs. TotalAlloc only grows, so no collection is needed.
func allocated(f func()) uint64 {
	var before, after runtime.MemStats
	runtime.ReadMemStats(&before)
	f()
	runtime.ReadMemStats(&after)
	return after.TotalAlloc - before.TotalAlloc
}

func TestDecodeFlowsBoundsWhatAnExporterCanClaim(t *testing.T) {
	held := flowFields.Load()
	e := NewExporter(0)
	t.Cleanup(func() {
		e.Close()
		if flowFields.Load() != held {
			t.Errorf("template fields leaked from the process budget: %d, was %d", flowFields.Load(), held)
		}
	})
	check := func(name string, limit uint64, data []byte, why string) {
		t.Helper()
		var skipped Skipped
		if got := allocated(func() { _, skipped = DecodeFlows(e, data, exported) }); got > limit {
			t.Errorf("%s: allocated %d bytes", name, got)
		}
		if skipped.Reason != why {
			t.Errorf("%s: %+v", name, skipped)
		}
	}
	// An expanded sFlow sample that claims four billion records.
	hostile := expandedSample(1, 1, 1)
	binary.BigEndian.PutUint32(hostile[len(hostile)-4:], 0xffffffff)
	check("sFlow record count", 64<<10, sflowDatagram(1, hostile), "invalid")
	// Templates that claim more fields than the datagram holds.
	check("v9 template count", 64<<10, v9(1, 1, set(0, pack(uint16(256), uint16(65000), uint16(1), uint16(4)))), "invalid")
	check("IPFIX template count", 64<<10, ipfix(1, 1, set(2, pack(uint16(256), uint16(65000), uint16(1), uint16(4)))), "invalid")
	check("IPFIX options count", 64<<10, ipfix(1, 1, set(3, pack(uint16(256), uint16(65000), uint16(1), uint16(1), uint16(4)))), "invalid")
	check("v9 options length", 64<<10, v9(1, 1, set(1, pack(uint16(256), uint16(60000), uint16(60000)))), "invalid")

	// A template whose fields take no bytes would turn a short set into thousands of values.
	empty := make([]field, 100)
	for i := range empty {
		empty[i] = field{uint16(i + 1), 0}
	}
	empty[0].size = 1
	DecodeFlows(e, v9(1, 1, templateSet(0, 256, empty...)), exported)
	var skipped Skipped
	if got := allocated(func() { _, skipped = DecodeFlows(e, v9(2, 1, set(256, make([]byte, 1400))), exported) }); got > 64<<10 || skipped.AwaitingTemplate != 1 {
		t.Errorf("zero-length fields: allocated %d, %+v", got, skipped)
	}
	// More fields than a real template needs.
	wide := make([]field, flowTemplateFields+1)
	for i := range wide {
		wide[i] = field{uint16(i + 1), 1}
	}
	DecodeFlows(e, v9(3, 1, templateSet(0, 257, wide...)), exported)
	if _, skipped = DecodeFlows(e, v9(4, 1, set(257, make([]byte, 400))), exported); skipped.AwaitingTemplate != 1 {
		t.Errorf("a template of %d fields was kept: %+v", len(wide), skipped)
	}

	// At most 256 templates. The first ones stay usable, later ones wait.
	for id := 0; id < 400; id++ {
		DecodeFlows(e, v9(uint32(10+id), 2, templateSet(0, uint16(1000+id), basic...)), exported)
	}
	if len(e.templates.held) != flowTemplates {
		t.Fatalf("held %d templates", len(e.templates.held))
	}
	data := basicRecord("192.0.2.10", "198.51.100.20", 1500, 51000, 443, 6)
	if flows, _ := DecodeFlows(e, v9(500, 2, set(1000, data)), exported); len(flows) != 1 {
		t.Errorf("template 1000 was kept")
	}
	if _, skipped = DecodeFlows(e, v9(501, 2, set(1399, data)), exported); skipped.AwaitingTemplate != 1 {
		t.Errorf("template 1399 was over the limit: %+v", skipped)
	}
	// After an hour without a resend a template is gone, and its place is free.
	later := exported.Add(flowTemplateAge)
	if _, skipped = DecodeFlows(e, v9(502, 2, set(1000, data)), later); skipped.AwaitingTemplate != 1 {
		t.Errorf("a template older than an hour was used: %+v", skipped)
	}
	if flows, _ := DecodeFlows(e, v9(503, 2, templateSet(0, 1399, basic...), set(1399, data)), later); len(flows) != 1 {
		t.Errorf("an expired template did not make room")
	}
	if len(e.templates.held) > flowTemplates {
		t.Errorf("held %d templates", len(e.templates.held))
	}
}

func TestFlowTemplateBudgetIsSharedByExporters(t *testing.T) {
	held := flowFields.Load()
	flowFields.Store(flowFieldBudget - 5)
	e := NewExporter(0)
	DecodeFlows(e, v9(1, 1, templateSet(0, 256, basic...)), exported)
	if len(e.templates.held) != 0 {
		t.Errorf("a template of %d fields was kept with room for 5", len(basic))
	}
	DecodeFlows(e, v9(2, 1, templateSet(0, 257, basic[:5]...)), exported)
	if len(e.templates.held) != 1 || flowFields.Load() != flowFieldBudget {
		t.Errorf("held %d, budget used %d", len(e.templates.held), flowFields.Load())
	}
	e.Close()
	if flowFields.Load() != flowFieldBudget-5 {
		t.Errorf("Close returned %d", flowFieldBudget-flowFields.Load())
	}
	flowFields.Store(held)
}

func FuzzDecodeFlows(f *testing.F) {
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 1, 2, 1, 2, 6}
	data := set(256, basicRecord("192.0.2.10", "198.51.100.20", 1500, 51000, 443, 6))
	f.Add(v5(1, 10, 0, one))
	f.Add(v9(1, 7, templateSet(0, 256, basic...), data))
	f.Add(v9(3, 7, set(1, pack(uint16(257), uint16(4), uint16(4), uint16(1), uint16(4), uint16(34), uint16(4))), set(257, pack(uint32(0), uint32(1000)))))
	f.Add(ipfix(0, 1, templateSet(2, 256, append(basic, field{96, 0xffff})...), data))
	f.Add(ipfix(0, 1, set(3, pack(uint16(258), uint16(3), uint16(1), uint16(149), uint16(4), uint16(305), uint16(4), uint16(306), uint16(4)))))
	f.Add(sflowDatagram(1, flowSample(1000, 3, 4, raw(1514, ethernet(0x0800, ipv4(6, "192.0.2.10", "198.51.100.20", 51000, 443)))),
		expandedSample(500, 5, 6, raw(90, ethernet(0x0800, ipv4(17, "192.0.2.10", "198.51.100.20", 5000, 53), 100)))))
	e := NewExporter(0)
	f.Fuzz(func(t *testing.T, b []byte) {
		if len(b) > MaxDatagram {
			return
		}
		panics := flowPanics.Load()
		var flows []Flow
		var skipped Skipped
		// One 8 KiB datagram may not cost more than 4 MiB, whatever it claims.
		if got := allocated(func() { flows, skipped = DecodeFlows(e, b, exported) }); got > 4<<20 {
			t.Fatalf("allocated %d bytes", got)
		}
		if flowPanics.Load() != panics {
			t.Fatal("the decoder panicked")
		}
		if skipped.Reason != "" && flows != nil {
			t.Fatalf("a refused datagram yielded flows: %+v", skipped)
		}
		for _, flow := range flows {
			if !flow.Src.IsValid() || !flow.Dst.IsValid() || len(flow.App) > flowApp || (flow.Rate == 0) != (flow.RateSource == "") {
				t.Fatalf("%+v", flow)
			}
		}
		if len(e.templates.held) > flowTemplates || len(e.sequences) > flowSequences || len(e.rates) > flowSequences+1 {
			t.Fatalf("state grew: %d templates, %d sequences, %d rates", len(e.templates.held), len(e.sequences), len(e.rates))
		}
	})
}

type capture struct {
	at   time.Time
	data []byte
}

func captured(t *testing.T, name string) []capture {
	t.Helper()
	f, err := os.Open("testdata/flow/chr-7.25.3-" + name + ".jsonl")
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var all []capture
	for scan := bufio.NewScanner(f); scan.Scan(); {
		var line struct{ T, Hex string }
		if err := json.Unmarshal(scan.Bytes(), &line); err != nil {
			t.Fatal(err)
		}
		at, err1 := time.Parse(time.RFC3339Nano, line.T)
		data, err2 := hex.DecodeString(line.Hex)
		if err1 != nil || err2 != nil {
			t.Fatal(err1, err2)
		}
		all = append(all, capture{at, data})
	}
	return all
}

// Export datagrams from a CHR on RouterOS 7.25.3, as captured in the lab. RouterOS sends its
// flow times as uptime (fields 22 and 21), its sampling inside every record, and no options data.
func TestDecodeFlowsRouterCaptures(t *testing.T) {
	for _, c := range []struct {
		name             string
		datagrams, flows int
		v6               int
		bytes            uint64
		rate             float64
		source           string
	}{
		{"v5", 63, 108, 0, 3784838, 0, ""},
		{"v9", 74, 144, 40, 3811888, 0, "unsampled"},
		{"ipfix", 73, 144, 40, 3819584, 0, ""},
		{"sampling-v9", 32, 45, 5, 237668, 10, "exporter"},
		{"sampling-ipfix", 28, 41, 2, 195217, 10, "exporter"},
		// With sampling off the router states none in every v9 record. Its IPFIX records then carry
		// no sampling fields, and version 5 has none, so those state nothing.
		// Export disabled and enabled, then a reboot: the sequence restarts and nothing is reported lost.
		{"restart-ipfix", 39, 88, 40, 1260985, 0, ""},
	} {
		e := NewExporter(0)
		all := captured(t, c.name)
		var flows, v6 int
		var bytes uint64
		for _, d := range all {
			got, skipped := DecodeFlows(e, d.data, d.at)
			if skipped != (Skipped{}) {
				t.Errorf("%s: %+v", c.name, skipped)
			}
			for _, f := range got {
				flows, bytes = flows+1, bytes+f.Bytes
				if f.Src.Is6() {
					v6++
				}
				// The router's clock was set from the host, so a flow ends shortly before it is exported.
				if late := d.at.Sub(f.Last); late < -5*time.Second || late > 5*time.Minute || f.First.After(f.Last) {
					t.Errorf("%s: first %v last %v received %v", c.name, f.First, f.Last, d.at)
				}
				if f.Rate != c.rate || f.RateSource != c.source {
					t.Errorf("%s: rate %v %q", c.name, f.Rate, f.RateSource)
				}
			}
		}
		if len(all) != c.datagrams || flows != c.flows || v6 != c.v6 || bytes != c.bytes {
			t.Errorf("%s: %d datagrams, %d flows, %d IPv6, %d bytes", c.name, len(all), flows, v6, bytes)
		}
		e.Close()
	}
}

// RouterOS sends a template before its first data. A collector that starts later sees data first.
func TestDecodeFlowsRouterDataBeforeTemplate(t *testing.T) {
	for _, name := range []string{"v9", "ipfix"} {
		e := NewExporter(0)
		var waited, flows int
		for _, d := range captured(t, name)[1:] {
			got, skipped := DecodeFlows(e, d.data, d.at)
			if skipped.Reason != "" || skipped.MissingPackets != 0 || (skipped.AwaitingTemplate > 0 && flows > 0) {
				t.Fatalf("%s: %+v after %d flows", name, skipped, flows)
			}
			waited += skipped.AwaitingTemplate
			flows += len(got)
		}
		if waited == 0 || flows == 0 {
			t.Errorf("%s: %d sets waited, %d flows", name, waited, flows)
		}
		e.Close()
	}
}

// The number of records or packets an exporter is told were lost on the way,
// after each datagram of a script: "r" refuses the numbered datagram unread, "d" decodes it.
func lostOnTheWay(t *testing.T, datagram func(n uint32) []byte, script ...any) (lost uint64) {
	t.Helper()
	e := NewExporter(0)
	for i := 0; i < len(script); i += 2 {
		b := datagram(uint32(script[i+1].(int)))
		if script[i] == "r" {
			e.Refused(b)
			continue
		}
		_, skipped := DecodeFlows(e, b, exported)
		if skipped.Reason != "" {
			t.Fatalf("datagram %v: %s", script[i+1], skipped.Reason)
		}
		lost += skipped.MissingPackets + skipped.MissingFlows
	}
	return lost
}

func TestRefusedDatagramsAreTakenOutOfTheGapTheyLeave(t *testing.T) {
	record := basicRecord("192.0.2.10", "198.51.100.20", 900, 51000, 443, 6)
	one := v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}
	// Each numbers its datagrams 1, 2, 3 and so on. NetFlow v5 and IPFIX count
	// the records sent before, three in each datagram here.
	v9s := func(n uint32) []byte { return v9(n, 1, templateSet(0, 256, basic...), set(256, record)) }
	sflows := func(n uint32) []byte { return sflowDatagram(n) }
	sflow6 := func(n uint32) []byte {
		return pack(uint32(5), uint32(2), ip("2001:db8::1"), uint32(7), n, uint32(1000), uint32(0))
	}
	v5s := func(n uint32) []byte { return v5(3*n, 600_000, 0, one, one, one) }
	ipfixes := func(n uint32) []byte {
		return ipfix(3*n, 1, templateSet(2, 256, basic...), set(256, slices.Concat(record, record, record)))
	}
	for _, c := range []struct {
		name     string
		datagram func(uint32) []byte
		each     uint64 // what one lost datagram counts
	}{{"NetFlow v9", v9s, 1}, {"sFlow", sflows, 1}, {"sFlow from an IPv6 agent", sflow6, 1}, {"NetFlow v5", v5s, 3}} {
		for _, s := range []struct {
			name   string
			script []any
			lost   uint64 // datagrams lost on the way
		}{
			{"nothing refused, two lost", []any{"d", 1, "d", 4}, 2},
			{"one refused", []any{"d", 1, "r", 2, "d", 3}, 0},
			{"a run refused", []any{"d", 1, "r", 2, "r", 3, "r", 4, "d", 5}, 0},
			{"refused twice over", []any{"d", 1, "r", 2, "r", 2, "d", 3}, 0},
			{"one lost before the refused one", []any{"d", 1, "r", 3, "d", 4}, 1},
			{"one lost after the refused one", []any{"d", 1, "r", 2, "d", 4}, 1},
			{"refused, then lost later", []any{"d", 1, "r", 2, "d", 3, "d", 5}, 1},
			// A full queue refuses what arrives while earlier datagrams still wait to be read.
			{"refused ahead of those still waiting", []any{"d", 1, "r", 5, "r", 7, "d", 2, "d", 3, "d", 4, "d", 6, "d", 8}, 0},
			{"refused ahead, one lost among those waiting", []any{"d", 1, "r", 5, "d", 2, "d", 4, "d", 6}, 1},
			{"refused before anything was read", []any{"r", 3, "d", 1, "d", 2, "d", 4}, 0},
			{"a restart forgets what was refused", []any{"d", 10, "r", 14, "d", 1, "d", 2, "d", 12, "d", 15}, 9 + 2},
		} {
			if got := lostOnTheWay(t, c.datagram, s.script...); got != s.lost*c.each {
				t.Errorf("%s, %s: %d lost on the way, want %d", c.name, s.name, got, s.lost*c.each)
			}
		}
	}
	// IPFIX numbers records and a refused datagram's count is not read. What
	// was lost before it is counted. Nothing is counted between it and the next one read.
	for _, s := range []struct {
		name   string
		script []any
		lost   uint64
	}{
		{"nothing refused, two lost", []any{"d", 1, "d", 4}, 6},
		{"one refused", []any{"d", 1, "r", 2, "d", 3}, 0},
		{"a run refused", []any{"d", 1, "r", 2, "r", 3, "d", 4}, 0},
		{"one lost before the refused one", []any{"d", 1, "r", 3, "d", 4}, 3},
		{"one lost after the refused one", []any{"d", 1, "r", 2, "d", 4}, 0},
		{"refused, then lost later", []any{"d", 1, "r", 2, "d", 3, "d", 5}, 3},
		{"refused ahead of those still waiting", []any{"d", 1, "r", 5, "d", 2, "d", 3, "d", 4, "d", 6}, 0},
		{"refused ahead, one lost among those waiting", []any{"d", 1, "r", 5, "d", 2, "d", 4, "d", 6}, 3},
	} {
		if got := lostOnTheWay(t, ipfixes, s.script...); got != s.lost {
			t.Errorf("IPFIX, %s: %d records lost on the way, want %d", s.name, got, s.lost)
		}
	}
}

// Refused datagrams are remembered as a bounded number of runs. Past the
// bound nothing refused is counted as lost on the way.
func TestRefusedDatagramsAreRememberedWithinABound(t *testing.T) {
	e := NewExporter(0)
	datagram := func(n uint32) []byte { return sflowDatagram(n) }
	DecodeFlows(e, datagram(1), exported)
	for n := uint32(3); n < 10_000; n += 2 {
		e.Refused(datagram(n))
	}
	for _, s := range e.sequences {
		if len(s.refused) > flowRefusals {
			t.Fatalf("%d runs held, limit %d", len(s.refused), flowRefusals)
		}
	}
	var lost uint64
	for n := uint32(2); n <= 10_001; n += 2 {
		_, skipped := DecodeFlows(e, datagram(n), exported)
		lost += skipped.MissingPackets
	}
	_, skipped := DecodeFlows(e, datagram(10_004), exported)
	if lost != 0 || skipped.MissingPackets != 3 {
		t.Fatalf("%d refused datagrams counted as lost on the way, then %d of 3 lost ones counted", lost, skipped.MissingPackets)
	}
	for _, s := range e.sequences {
		if len(s.refused) != 0 {
			t.Fatalf("%d runs still held after the sequence passed them", len(s.refused))
		}
	}
}

func TestRefusedReadsAnyBytes(t *testing.T) {
	record := basicRecord("192.0.2.10", "198.51.100.20", 900, 51000, 443, 6)
	for _, b := range [][]byte{
		v5(1, 600_000, 0, v5flow{"192.0.2.10", "198.51.100.20", 3, 4, 10, 1500, 540_000, 599_000, 51000, 443, 6}),
		v9(1, 1, set(256, record)), ipfix(1, 1, set(256, record)), sflowDatagram(1),
		pack(uint32(5), uint32(2), ip("2001:db8::1"), uint32(7), uint32(1), uint32(1000), uint32(0)),
	} {
		e := NewExporter(0)
		for n := 0; n <= len(b); n++ {
			e.Refused(b[:n])
		}
		if len(e.sequences) != 1 {
			t.Fatalf("%d sequences from one datagram and its beginnings", len(e.sequences))
		}
	}
	e := NewExporter(0)
	for n := range uint32(1000) {
		e.Refused(v9(1, n))
	}
	if len(e.sequences) != flowSequences {
		t.Fatalf("%d sequences held, limit %d", len(e.sequences), flowSequences)
	}
}
