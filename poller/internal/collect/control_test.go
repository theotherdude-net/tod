package collect

import (
	"bytes"
	"encoding/json"
	"log/slog"
	"net/netip"
	"testing"
	"time"

	"github.com/google/uuid"
)

func TestControlRejectsReplay(t *testing.T) {
	now, rows := fixture(t)
	c := NewControl(now)
	deliver := func(at time.Time, name string, list []Binding) bool {
		data, err := json.Marshal(map[string]any{"collector": name, "issued": at, "expires": at.Add(time.Minute), "bindings": list,
			"limits": map[string]int{"device_rate": 200, "device_burst": 2000, "tenant_rate": 1000, "tenant_bytes": 1048576}})
		if err != nil {
			t.Fatal(err)
		}
		return c.Apply(data, now.Add(time.Second))
	}
	if !deliver(now, "main", rows) || !c.Limit.Allow(rows[0].TenantID.String(), rows[0].DeviceID.String(), now) {
		t.Fatal("valid binding rejected")
	}
	if !deliver(now.Add(time.Second), "main", []Binding{}) {
		t.Fatal("revocation rejected")
	}
	if deliver(now, "main", rows) || deliver(now.Add(2*time.Second), "other", rows) || deliver(now.Add(time.Minute), "main", rows) {
		t.Fatal("accepted stale, foreign or future snapshot")
	}
	if c.Limit.Allow(rows[0].TenantID.String(), rows[0].DeviceID.String(), now) {
		t.Fatal("grant resurrected")
	}
}

func TestHealthRetryBound(t *testing.T) {
	now, rows := fixture(t)
	c := NewControl(now)
	h := c.Health
	r := sample(now, rows[0])
	for i := 0; i < 5000; i++ {
		r.BindingID = uuid.NewString()
		h.Drop(r, "overload", 2)
		h.Unmatched("syslog", netip.AddrFrom16([16]byte{0x20, 1, 0xd, 0xb8, 14: byte(i >> 8), byte(i)}), "unknown")
	}
	first := h.Frame()
	if len(first) > 128<<10 || bytes.Contains(first, []byte("link up")) || bytes.Contains(first, []byte(r.TenantID)) {
		t.Fatal("unsafe report")
	}
	var payload struct {
		Boot      uuid.UUID `json:"boot_id"`
		Seq       int
		Drops     []struct{ Count int }
		Unmatched []struct{ Count int }
	}
	if err := json.Unmarshal(first, &payload); err != nil {
		t.Fatal(err)
	}
	if payload.Boot == uuid.Nil || payload.Seq != 1 || len(payload.Drops) > 256 || len(payload.Unmatched) > 256 {
		t.Fatal("unbounded or missing health")
	}
	total := 0
	for _, d := range payload.Drops {
		total += d.Count
	}
	for _, d := range payload.Unmatched {
		total += d.Count
	}
	if total != 15000 {
		t.Fatal("loss accounting", total)
	}
	h.Drop(r, "publish_failed", 3)
	if c.Apply([]byte(`{"ack":1,"boot_id":"00000000-0000-4000-8000-000000000005"}`), now) || !bytes.Equal(h.Frame(), first) {
		t.Fatal("wrong boot or changed retry")
	}
	ack, _ := json.Marshal(map[string]any{"ack": 1, "boot_id": payload.Boot})
	if !c.Apply(ack, now) || c.Apply(ack, now) {
		t.Fatal("ack identity")
	}
	if err := json.Unmarshal(h.Frame(), &payload); err != nil || payload.Seq != 2 || len(payload.Drops) != 1 || payload.Drops[0].Count != 3 || len(payload.Unmatched) != 0 {
		t.Fatal("pending delta lost", err)
	}
}

func BenchmarkUnmatched(b *testing.B) {
	h := NewControl(time.Now()).Health
	ip := netip.MustParseAddr("192.0.2.1")
	for b.Loop() {
		h.Unmatched("syslog", ip, "unknown")
	}
}

// One organization's assignment with an unusable address does not stop the
// other organization's collection, and the log says so once, by ID.
func TestControlKeepsCollectingBesideAnUnusableAddress(t *testing.T) {
	now, rows := fixture(t)
	if rows[0].TenantID == rows[1].TenantID {
		t.Fatal("the fixture's assignments share an organization")
	}
	var logged bytes.Buffer
	before := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&logged, nil)))
	defer slog.SetDefault(before)
	lines := func() int { return bytes.Count(logged.Bytes(), []byte("\n")) }
	c := NewControl(now)
	issued := now
	deliver := func(list []Binding) bool {
		issued = issued.Add(time.Second)
		data, err := json.Marshal(map[string]any{"collector": "main", "issued": issued, "expires": issued.Add(time.Minute), "bindings": list,
			"limits": map[string]int{"device_rate": 200, "device_burst": 2000, "tenant_rate": 1000, "tenant_bytes": 1048576}})
		if err != nil {
			t.Fatal(err)
		}
		return c.Apply(data, issued)
	}
	collects := func(b Binding) bool {
		return Resolve(Path{Now: issued, Collector: "main", Kind: b.Path, Listener: b.Listener, Protocol: b.Protocol, Verified: true,
			TenantID: b.TenantID, SiteID: b.SiteID, DeviceID: b.DeviceID}, b.Address, c.Sources.Load()).Binding == b
	}
	bad := rows[0]
	bad.ID, bad.DeviceID, bad.Address = uuid.New(), uuid.New(), netip.MustParseAddr("169.254.10.10")
	if !deliver(rows) || lines() != 0 {
		t.Fatalf("a good snapshot: %s", logged.String())
	}
	for range 3 {
		if !deliver([]Binding{rows[0], bad, rows[1]}) || !collects(rows[0]) || !collects(rows[1]) || collects(bad) {
			t.Fatal("one unusable address stopped collection")
		}
	}
	if lines() != 1 || !bytes.Contains(logged.Bytes(), []byte("count=1")) || !bytes.Contains(logged.Bytes(), []byte(bad.ID.String())) ||
		bytes.Contains(logged.Bytes(), []byte("169.254")) || bytes.Contains(logged.Bytes(), []byte(rows[0].Address.String())) {
		t.Errorf("logged: %s", logged.String())
	}
	// A repeated confirmation and an old snapshot are ordinary. Neither is logged.
	issued = issued.Add(-time.Minute)
	if deliver(rows) || c.Apply([]byte(`{"ack":1,"boot_id":"00000000-0000-4000-8000-000000000005"}`), now) || lines() != 1 {
		t.Errorf("logged: %s", logged.String())
	}
	issued = issued.Add(time.Minute)
	// A broken snapshot is refused whole, as before, and said once. The last accepted one stays.
	broken := rows[0]
	broken.Revision = 0
	for range 3 {
		if deliver([]Binding{broken, rows[1]}) || !collects(rows[1]) {
			t.Fatal("a broken snapshot was applied")
		}
	}
	if lines() != 2 || !bytes.Contains(logged.Bytes(), []byte("invalid source assignment")) {
		t.Errorf("logged: %s", logged.String())
	}
	first := deliver(rows)
	if again := deliver(rows); !first || !again || lines() != 4 || !collects(rows[0]) {
		t.Errorf("recovery: %s", logged.String())
	}
}
