package collect

import (
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
	"unicode"
	"unicode/utf8"
)

var (
	syslogReceived = time.Date(2026, 11, 18, 8, 44, 0, 0, time.UTC)
	syslogZone     = time.FixedZone("", 2*3600)
)

func intp(v int) *int { return &v }

// Each fixture is one datagram in a format the RouterOS 7.26 manual documents,
// or RFC 5424, with documentation addresses.
func TestParseSyslogReplay(t *testing.T) {
	inputs, err := filepath.Glob("testdata/syslog/*.log")
	if err != nil || len(inputs) != 5 {
		t.Fatalf("fixtures: %v %v", inputs, err)
	}
	replay := func(order []string) map[string]string {
		got := map[string]string{}
		for _, name := range order {
			raw, err := os.ReadFile(name)
			if err != nil {
				t.Fatal(err)
			}
			out, err := json.Marshal(ParseSyslog(raw, syslogReceived, syslogZone))
			if err != nil {
				t.Fatal(err)
			}
			got[name] = string(out)
		}
		return got
	}
	got := replay(inputs)
	for _, name := range inputs {
		want, err := os.ReadFile(strings.TrimSuffix(name, ".log") + ".json")
		if err != nil {
			t.Fatal(err)
		}
		var a, b any
		if json.Unmarshal(want, &a) != nil || json.Unmarshal([]byte(got[name]), &b) != nil {
			t.Fatalf("%s: bad JSON %s", name, got[name])
		}
		if !reflect.DeepEqual(a, b) {
			t.Errorf("%s\n got %s\nwant %s", name, got[name], want)
		}
	}
	reversed := make([]string, len(inputs))
	for i, name := range inputs {
		reversed[len(inputs)-1-i] = name
	}
	if !reflect.DeepEqual(got, replay(reversed)) {
		t.Error("output depends on order")
	}
}

func TestParseSyslogPlanAssertion(t *testing.T) {
	e := ParseSyslog([]byte("<27>Nov 18 10:43:49 MikroTik login failure for user guest from 192.0.2.17 via ssh"), syslogReceived, nil)
	if e.Facility == nil || *e.Facility != 3 || e.Severity == nil || *e.Severity != 3 {
		t.Fatalf("facility %v severity %v", e.Facility, e.Severity)
	}
	// Unknown zone: the text is kept, no instant and no drift are claimed.
	if e.DeviceTime != nil || e.Drift != nil || e.DeviceTimeText != "Nov 18 10:43:49" || e.Attributes["host"] != "MikroTik" {
		t.Fatalf("%+v", e)
	}
}

func TestParseSyslogTime(t *testing.T) {
	at := func(s string) time.Time {
		v, err := time.Parse(time.RFC3339, s)
		if err != nil {
			t.Fatal(err)
		}
		return v
	}
	cases := []struct {
		name, in, received string
		zone               *time.Location
		want               string
		drift              int
	}{
		{"december seen in january", "<13>Dec 31 23:59:58 r1 x", "2027-01-01T00:00:05Z", time.UTC, "2026-12-31T23:59:58Z", -7},
		{"january seen in december", "<13>Jan  1 00:00:03 r1 x", "2026-12-31T23:59:58Z", time.UTC, "2027-01-01T00:00:03Z", 5},
		{"padded day", "<13>Nov  8 01:02:03 r1 x", "2026-11-08T01:02:03Z", time.UTC, "2026-11-08T01:02:03Z", 0},
		{"leap day", "<13>Feb 29 12:00:00 r1 x", "2028-02-29T12:00:10Z", time.UTC, "2028-02-29T12:00:00Z", -10},
		{"offset without colon", "<13>2026-11-18T10:43:49+0200 r1 x", "2026-11-18T08:44:00Z", nil, "2026-11-18T08:43:49Z", -11},
		{"offset wins over the configured zone", "<13>2026-11-18T10:43:49+02:00 r1 x", "2026-11-18T08:44:00Z", time.UTC, "2026-11-18T08:43:49Z", -11},
		{"no offset uses the zone", "<13>2026-11-18T10:43:49 r1 x", "2026-11-18T08:44:00Z", syslogZone, "2026-11-18T08:43:49Z", -11},
		{"clock a year behind", "<13>2025-11-18T08:44:00Z r1 x", "2026-11-18T08:44:00Z", nil, "2025-11-18T08:44:00Z", -365 * 86400},
	}
	for _, c := range cases {
		e := ParseSyslog([]byte(c.in), at(c.received), c.zone)
		if e.DeviceTime == nil || !e.DeviceTime.Equal(at(c.want)) || e.Drift == nil || *e.Drift != c.drift || e.Message != "x" {
			t.Errorf("%s: %+v drift %v", c.name, e, e.Drift)
		}
	}
	for _, in := range []string{"<13>2026-11-18T10:43:49 r1 x", "<13>Nov 18 10:43:49 r1 x"} {
		e := ParseSyslog([]byte(in), syslogReceived, nil)
		if e.DeviceTime != nil || e.Drift != nil || e.DeviceTimeText == "" || e.Message != "x" {
			t.Errorf("unknown zone %q: %+v", in, e)
		}
	}
	// Not a date: the rest is the message.
	e := ParseSyslog([]byte("<13>Foo 99 10:43:49 r1 x"), syslogReceived, time.UTC)
	if e.DeviceTimeText != "" || e.Message != "Foo 99 10:43:49 r1 x" || len(e.Attributes) != 0 {
		t.Errorf("%+v", e)
	}
}

func TestParseSyslogFormats(t *testing.T) {
	cases := []struct {
		name, in string
		want     Event
	}{
		{"empty", "", Event{}},
		{"plain sentence", "Hello world", Event{Message: "Hello world"}},
		{"one topic", "info hello", Event{Severity: intp(6), Program: "info", Message: "hello"}},
		{"topic without severity", "dhcp,debug,packet x", Event{Severity: intp(7), Program: "dhcp,debug,packet", Message: "x"}},
		{"feature topics only", "wireguard,script x", Event{Program: "wireguard,script", Message: "x"}},
		{"priority out of range", "<999>x", Event{Message: "<999>x"}},
		{"priority only", "<13>", Event{Severity: intp(5), Facility: intp(1)}},
		{"priority and text", "<13>just text here", Event{Severity: intp(5), Facility: intp(1), Message: "just text here"}},
		{"rfc5424 nil fields", "<14>1 - - - - - - hi", Event{Severity: intp(6), Facility: intp(1), Message: "hi"}},
		{"rfc5424 cut short", "<14>1 2026-11-18T08:43:49Z host", Event{Severity: intp(6), Facility: intp(1), Message: "1 2026-11-18T08:43:49Z host"}},
		{"cef with priority and escapes", `<134>CEF:0|V\|x|P|1|7|firewall,info|Low|msg=a\=b c\\d cs1=x y`,
			Event{Severity: intp(6), Facility: intp(16), Program: "firewall,info", Message: `a=b c\d`,
				Attributes: map[string]string{"cef_vendor": "V|x", "cef_product": "P", "cef_version": "1", "cef_class": "7", "cs1": "x y"}}},
		{"cef numeric severity", "CEF:0|V|P|1|7|n|9|msg=m", Event{Severity: intp(2), Program: "n", Message: "m",
			Attributes: map[string]string{"cef_vendor": "V", "cef_product": "P", "cef_version": "1", "cef_class": "7"}}},
		{"cef severity from topics", "CEF:0|V|P|1|7|system,warning|odd|msg=m", Event{Severity: intp(4), Program: "system,warning", Message: "m",
			Attributes: map[string]string{"cef_vendor": "V", "cef_product": "P", "cef_version": "1", "cef_class": "7"}}},
		{"cef without msg", "CEF:0|V|P|1|7|n|Medium|free text", Event{Severity: intp(4), Program: "n", Message: "free text",
			Attributes: map[string]string{"cef_vendor": "V", "cef_product": "P", "cef_version": "1", "cef_class": "7"}}},
		{"cef cut short", "CEF:0|V|P|1", Event{Message: "CEF:0|V|P|1"}},
	}
	for _, c := range cases {
		if got := ParseSyslog([]byte(c.in), syslogReceived, nil); !reflect.DeepEqual(got, c.want) {
			a, _ := json.Marshal(got)
			b, _ := json.Marshal(c.want)
			t.Errorf("%s\n got %s\nwant %s", c.name, a, b)
		}
	}
}

func TestCleanTextForSyslogAndTraps(t *testing.T) {
	for _, tc := range []struct{ input, want string }{
		{"", ""},
		{"  plain   text  \r\n", "  plain   text"},
		{"\tline\nbreak\rnext\x00\x7f", " line breaknext"},
		{"a\xff\xfeb\x80\x81", "a\ufffdb\ufffd"},
		{"\ufeffé\u202a→\u202c\u2067港\u2069\u2029\u00a0 ", "é→港\u00a0"},
		{strings.Repeat("a", syslogInput), strings.Repeat("a", syslogInput)},
	} {
		buf := []byte(tc.input)
		got := clean(buf)
		if string(buf) != tc.input {
			t.Fatal("changed the input buffer")
		}
		clear(buf)
		if got != tc.want {
			t.Errorf("clean returned %q, want %q", got, tc.want)
		}
	}
}

func TestParseSyslogHostileText(t *testing.T) {
	e := ParseSyslog([]byte("<13>a\x00b\x1b[31mred\x1b[0m\tc\r\nd\x7f\xff\xc2\x9b\u202e\u2028e"), syslogReceived, nil)
	if e.Message != "ab[31mred[0m c d\ufffde" {
		t.Errorf("%q", e.Message)
	}
	e = ParseSyslog([]byte("<13>"+strings.Repeat("é", 5000)), syslogReceived, nil)
	if utf8.RuneCountInString(e.Message) != 2048 || !e.Truncated {
		t.Errorf("%d %v", utf8.RuneCountInString(e.Message), e.Truncated)
	}
	e = ParseSyslog([]byte("<13>"+strings.Repeat("a", 2048)), syslogReceived, nil)
	if len(e.Message) != 2048 || e.Truncated {
		t.Errorf("%d %v", len(e.Message), e.Truncated)
	}
	e = ParseSyslog([]byte(strings.Repeat("x", 70000)), syslogReceived, nil)
	if len(e.Message) != 2048 || !e.Truncated {
		t.Errorf("%d %v", len(e.Message), e.Truncated)
	}
	var b strings.Builder
	b.WriteString("CEF:0|V|P|1|7|n|Low|")
	for i := range 300 {
		b.WriteString("k" + strings.Repeat("y", i%20) + string(rune('a'+i%26)) + "=" + strings.Repeat(`"<`, 40) + " ")
	}
	checkSyslogBounds(t, ParseSyslog([]byte(b.String()), syslogReceived, nil))
}

// The limits the API consumer and the table enforce. An event outside them
// would be discarded whole.
func checkSyslogBounds(t *testing.T, e Event) {
	t.Helper()
	fields := []string{e.Message, e.Program, e.DeviceTimeText}
	for k, v := range e.Attributes {
		fields = append(fields, k, v)
	}
	for _, s := range fields {
		if !utf8.ValidString(s) {
			t.Fatalf("invalid UTF-8 %q", s)
		}
		for _, r := range s {
			if unicode.IsControl(r) {
				t.Fatalf("control character in %q", s)
			}
		}
	}
	if utf8.RuneCountInString(e.Message) > 2048 || utf8.RuneCountInString(e.Program) > 2048 || utf8.RuneCountInString(e.DeviceTimeText) > 128 {
		t.Fatalf("field too long: %d %d %d", len(e.Message), len(e.Program), len(e.DeviceTimeText))
	}
	if e.Severity != nil && (*e.Severity < 0 || *e.Severity > 7) || e.Facility != nil && (*e.Facility < 0 || *e.Facility > 23) {
		t.Fatalf("priority out of range %v %v", e.Severity, e.Facility)
	}
	if (e.DeviceTime == nil) != (e.Drift == nil) {
		t.Fatal("drift without device time")
	}
	// Go escapes at least as much as PostgreSQL's jsonb text, which adds two
	// separator spaces per pair.
	attributes, err := json.Marshal(e.Attributes)
	if err != nil || len(attributes)+2*len(e.Attributes) > 8192 {
		t.Fatalf("attributes %d bytes: %v", len(attributes), err)
	}
	if _, err := json.Marshal(e); err != nil {
		t.Fatal(err)
	}
}

func FuzzParseSyslog(f *testing.F) {
	inputs, _ := filepath.Glob("testdata/syslog/*.log")
	for _, name := range inputs {
		raw, err := os.ReadFile(name)
		if err != nil {
			f.Fatal(err)
		}
		f.Add(raw)
	}
	f.Add([]byte("<13>Feb 29 12:00:00 r1 x"))
	f.Add([]byte("<14>1 - - - - - [a b=\"\\\"] x"))
	f.Add([]byte(`CEF:0|\||\\|||a,b|10|a=\= b=`))
	f.Fuzz(func(t *testing.T, data []byte) {
		for _, zone := range []*time.Location{nil, syslogZone} {
			e := ParseSyslog(data, syslogReceived, zone)
			checkSyslogBounds(t, e)
			if again := ParseSyslog(data, syslogReceived, zone); !reflect.DeepEqual(e, again) {
				t.Fatal("not deterministic")
			}
		}
	})
}

func BenchmarkParseSyslog(b *testing.B) {
	inputs, _ := filepath.Glob("testdata/syslog/*.log")
	var raw [][]byte
	for _, name := range inputs {
		data, err := os.ReadFile(name)
		if err != nil {
			b.Fatal(err)
		}
		raw = append(raw, data)
	}
	b.ReportAllocs()
	for i := 0; b.Loop(); i++ {
		ParseSyslog(raw[i%len(raw)], syslogReceived, syslogZone)
	}
}

// Datagrams a CHR 7.25.3 sent in each remote log format, captured on 2026-12-24.
// The text field is for readers. The hex is what is parsed.
func TestParseSyslogRouterCaptures(t *testing.T) {
	var rows []struct {
		Settings, Received, Hex string
		Want                    Event
	}
	data, err := os.ReadFile("testdata/chr-7.25.3-syslog.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &rows); err != nil || len(rows) < 30 {
		t.Fatal(err, len(rows))
	}
	for i, r := range rows {
		received, err := time.Parse(time.RFC3339Nano, r.Received)
		if err != nil {
			t.Fatal(err)
		}
		packet, err := hex.DecodeString(r.Hex)
		if err != nil {
			t.Fatal(err)
		}
		got, _ := json.Marshal(ParseSyslog(packet, received, nil))
		want, _ := json.Marshal(r.Want)
		if string(got) != string(want) {
			t.Errorf("row %d (%s)\n got %s\nwant %s", i, r.Settings, got, want)
		}
	}
	// One ordinary first word is not a topic list.
	e := ParseSyslog([]byte("<30>2026-12-24T17:02:01.553+00:00 fixture-chr info rotated"), syslogReceived, nil)
	if e.Program != "" || e.Message != "info rotated" {
		t.Errorf("first word taken as topics: %+v", e)
	}
}
