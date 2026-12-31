package collect

import (
	"encoding/json"
	"testing"
	"time"

	"github.com/google/uuid"
)

func TestDecodeEventSyslogOnly(t *testing.T) {
	received := time.Date(2026, 11, 18, 8, 44, 0, 0, time.UTC)
	body, drop := DecodeEvent("syslog", []byte("<27>2026-11-18T10:43:49+02:00 r1 link down"), received)
	var e Event
	if drop != "" || json.Unmarshal(body, &e) != nil || e.Message != "link down" || e.Drift == nil || *e.Drift != -11 {
		t.Fatalf("%s %q", body, drop)
	}
	// A time without an offset is text until a zone is configured.
	body, drop = DecodeEvent("syslog", []byte("<27>Nov 18 10:43:49 r1 link down"), received)
	e = Event{}
	if drop != "" || json.Unmarshal(body, &e) != nil || e.DeviceTime != nil || e.DeviceTimeText != "Nov 18 10:43:49" {
		t.Fatalf("%s %q", body, drop)
	}
	if body, drop = DecodeEvent("syslog", nil, received); drop != "" || string(body) != `{"message":""}` {
		t.Fatalf("%s %q", body, drop)
	}
	for _, source := range []string{"flow", ""} {
		if body, drop := DecodeEvent(source, []byte("x"), received); drop != "invalid" || body != nil {
			t.Fatalf("%s decoded as %s", source, body)
		}
	}
}

// The parser gets the time the datagram was received, which for an agent
// record is earlier than the time the collector handles it.
func TestIngressDecodesAtReceiptTime(t *testing.T) {
	now, rows := fixture(t)
	b := rows[0]
	b.Path, b.Listener = "local", "syslog"
	c := NewControl(now)
	s, err := NewSources("main", now, now.Add(time.Minute), []Binding{b})
	if err != nil {
		t.Fatal(err)
	}
	c.Limit.Assign(s)
	c.Sources.Store(s)
	in := NewIngress(c, DecodeEvent)
	line := "<27>" + now.Add(-5*time.Second).UTC().Format(time.RFC3339) + " r1 link down"
	in.handle(Packet{Data: []byte(line), ID: uuid.New(), Address: b.Address, ReceivedAt: now,
		Path: Path{Kind: "local", Collector: "main", Protocol: "syslog", Listener: "syslog", Verified: true}}, now)
	part := in.Out.next(now, true)
	var records []struct{ Body Event }
	if part == nil || json.Unmarshal(part.data, &records) != nil || len(records) != 1 {
		t.Fatal("no batch")
	}
	if e := records[0].Body; e.Message != "link down" || e.Drift == nil || *e.Drift != -5 {
		t.Fatalf("%+v", e)
	}
}
