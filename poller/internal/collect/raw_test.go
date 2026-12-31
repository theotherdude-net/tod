package collect

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
)

// rawFixture serves one agent binding whose listener is the enrollment ID.
func rawFixture(t *testing.T) (*Ingress, Binding, time.Time, *int) {
	t.Helper()
	now, rows := fixture(t)
	b := rows[0]
	b.Listener = uuid.NewString()
	c := NewControl(now)
	s, err := NewSources("main", now, now.Add(time.Minute), []Binding{b})
	if err != nil {
		t.Fatal(err)
	}
	c.Limit.Assign(s)
	c.Sources.Store(s)
	calls := new(int)
	in := NewIngress(c, func(source string, data []byte, _ time.Time) (json.RawMessage, string) {
		*calls++
		if source != "syslog" || !strings.HasPrefix(string(data), "<13>") {
			t.Fatal("unexpected input")
		}
		return json.RawMessage(`{"message":"fixture"}`), ""
	})
	return in, b, now, calls
}

type rawRecord struct {
	ID   string    `json:"id"`
	At   time.Time `json:"at"`
	Data []byte    `json:"data"`
}

func rawMessage(b Binding, at time.Time, change func(m map[string]any)) (string, []byte) {
	m := map[string]any{
		"tenant_id": b.TenantID.String(), "site_id": b.SiteID.String(), "device_id": b.DeviceID.String(),
		"binding_id": b.ID.String(), "revision": b.Revision, "agent_id": b.Listener, "protocol": b.Protocol,
		"address": b.Address.String(),
		"records": []rawRecord{{uuid.NewString(), at, []byte("<13>first")}, {uuid.NewString(), at, []byte("<13>second")}},
	}
	if change != nil {
		change(m)
	}
	data, _ := json.Marshal(m)
	return "telemetry.raw.main." + m["tenant_id"].(string) + "." + m["binding_id"].(string), data
}

func drain(t *testing.T, in *Ingress, now time.Time) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), time.Second)
	defer cancel()
	for len(in.Queue.packets) > 0 {
		in.handle(in.Queue.Take(ctx), now)
	}
}

func TestRawAgentBatchAdmitted(t *testing.T) {
	in, b, now, calls := rawFixture(t)
	// An agent may deliver long after receipt. Its own time is kept.
	at := now.Add(-10 * time.Minute)
	subject, data := rawMessage(b, at, nil)
	if n := in.Raw(subject, data); n != 2 {
		t.Fatal("queued", n)
	}
	drain(t, in, now)
	part := in.Out.next(now, true)
	if *calls != 2 || part == nil {
		t.Fatal("agent records not decoded", *calls)
	}
	r := part.first
	if r.Match != "agent" || r.TenantID != b.TenantID.String() || r.BindingID != b.ID.String() || r.Revision != b.Revision ||
		r.SiteID == nil || *r.SiteID != b.SiteID.String() || r.DeviceID == nil || *r.DeviceID != b.DeviceID.String() ||
		r.SourceAddress != b.Address.String() || !r.ReceivedAt.Equal(at) || r.Source != "syslog" {
		t.Fatalf("wrong attribution %+v", r)
	}
}

func TestRawRejectsWhatTheBindingDoesNotCover(t *testing.T) {
	other := uuid.NewString()
	cases := map[string]func(m map[string]any){
		"tenant":     func(m map[string]any) { m["tenant_id"] = other },
		"site":       func(m map[string]any) { m["site_id"] = other },
		"device":     func(m map[string]any) { m["device_id"] = other },
		"binding":    func(m map[string]any) { m["binding_id"] = other },
		"enrollment": func(m map[string]any) { m["agent_id"] = other },
		"revision":   func(m map[string]any) { m["revision"] = m["revision"].(int64) + 1 },
		"protocol":   func(m map[string]any) { m["protocol"] = "trap" },
		"address":    func(m map[string]any) { m["address"] = "203.0.113.222" },
		"empty":      func(m map[string]any) { m["records"] = []rawRecord{} },
		"too many": func(m map[string]any) {
			rows := make([]rawRecord, 257)
			for i := range rows {
				rows[i] = rawRecord{uuid.NewString(), time.Now(), []byte("<13>x")}
			}
			m["records"] = rows
		},
		"no data": func(m map[string]any) { m["records"] = []rawRecord{{uuid.NewString(), time.Now(), nil}} },
		"oversize": func(m map[string]any) {
			m["records"] = []rawRecord{{uuid.NewString(), time.Now(), make([]byte, MaxDatagram+1)}}
		},
		"no identity": func(m map[string]any) { m["records"] = []rawRecord{{uuid.Nil.String(), time.Now(), []byte("<13>x")}} },
		"unknown":     func(m map[string]any) { m["protocol"] = "netflow" },
	}
	for name, change := range cases {
		t.Run(name, func(t *testing.T) {
			in, b, now, calls := rawFixture(t)
			subject, data := rawMessage(b, now, change)
			in.Raw(subject, data)
			drain(t, in, now)
			frame := string(in.control.Health.Frame())
			if *calls != 0 || in.Out.next(now, true) != nil {
				t.Fatal("decoded or published an unverified record")
			}
			// Agent losses are drops. Unmatched entries name UDP listeners only.
			if strings.Contains(frame, b.Listener) || strings.Contains(frame, other) || !strings.Contains(frame, `"unmatched":[]`) {
				t.Fatal("identity leaked into health", frame)
			}
			if name != "unknown" && !strings.Contains(frame, `"reason":"invalid"`) && !strings.Contains(frame, `"reason":"oversize"`) {
				t.Fatal("loss not counted", frame)
			}
		})
	}
}

func TestRawSubjectAndSnapshotMustAgree(t *testing.T) {
	in, b, now, calls := rawFixture(t)
	_, data := rawMessage(b, now, nil)
	for _, subject := range []string{
		"telemetry.raw.main." + uuid.NewString() + "." + b.ID.String(),
		"telemetry.raw.main." + b.TenantID.String() + "." + uuid.NewString(),
		"telemetry.raw.other." + b.TenantID.String() + "." + b.ID.String(),
		"telemetry.delivery.main",
	} {
		if in.Raw(subject, data) != 0 {
			t.Fatal("accepted", subject)
		}
	}
	if in.Raw("telemetry.raw.main."+b.TenantID.String()+"."+b.ID.String(), []byte(`{"protocol":`)) != 0 ||
		in.Raw("x", make([]byte, maxRawMessage+1)) != 0 {
		t.Fatal("accepted malformed batch")
	}
	// A revoked or expired assignment discards work that was already queued.
	subject, data := rawMessage(b, now, nil)
	if in.Raw(subject, data) != 2 {
		t.Fatal("valid batch refused")
	}
	drain(t, in, now.Add(time.Minute))
	if *calls != 0 || in.Out.next(now, true) != nil {
		t.Fatal("stale assignment used")
	}
}
