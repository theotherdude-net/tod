package collect

import (
	"encoding/json"
	"os"
	"testing"
	"time"
)

// Check the shared replay expectations independently of any collector implementation.
func TestReplayFixture(t *testing.T) {
	data, err := os.ReadFile("testdata/replay.json")
	if err != nil {
		t.Fatal(err)
	}
	var corpus struct {
		ReceivedAt time.Time
		Bindings   map[string]struct{ Tenant, Site, Device, Address string }
		Packets    map[string]struct {
			Wire   string
			Repeat int
			Event  json.RawMessage
		}
		Cases []struct {
			Name, Packet, Path, Binding, Outcome, Reason string
			Count, Attempts                              int
		}
		Totals struct{ Received, Stored, Rejected, Dropped, Pending, Deduplicated int }
	}
	if err := json.Unmarshal(data, &corpus); err != nil {
		t.Fatal(err)
	}
	a, b := corpus.Bindings["agent"], corpus.Bindings["vpn"]
	if corpus.ReceivedAt.IsZero() || a.Address != "192.0.2.1" || a.Address != b.Address ||
		a.Tenant == b.Tenant || a.Site == b.Site || a.Device == b.Device {
		t.Fatal("need two independent owners of the same address and a fixed receipt time")
	}
	var received, duplicates int
	counts := map[string]int{}
	names := map[string]bool{}
	for _, c := range corpus.Cases {
		p, ok := corpus.Packets[c.Packet]
		if !ok || p.Repeat < 1 || names[c.Name] || c.Name == "" || c.Count < 1 || c.Attempts < 1 {
			t.Fatalf("invalid replay case %q", c.Name)
		}
		names[c.Name] = true
		size := len(p.Wire) * p.Repeat
		if (size > 8192) != (c.Reason == "oversize") {
			t.Fatalf("%s: size %d contradicts reason %q", c.Name, size, c.Reason)
		}
		if c.Outcome == "stored" {
			_, known := corpus.Bindings[c.Path]
			if !known || c.Path != c.Binding || len(p.Event) == 0 || c.Reason != "" {
				t.Fatalf("%s: invalid projection or owner", c.Name)
			}
			duplicates += c.Count * (c.Attempts - 1)
		} else if c.Outcome != "pending" && c.Reason == "" {
			t.Fatalf("%s: missing loss reason", c.Name)
		} else if c.Binding != "" {
			t.Fatalf("%s: non-stored input owns a row", c.Name)
		}
		counts[c.Outcome] += c.Count
		received += c.Count
	}
	w := corpus.Totals
	if received != w.Received || counts["stored"] != w.Stored || counts["rejected"] != w.Rejected ||
		counts["dropped"] != w.Dropped || counts["pending"] != w.Pending || duplicates != w.Deduplicated ||
		received != w.Stored+w.Rejected+w.Dropped+w.Pending {
		t.Fatalf("receipts=%d outcomes=%v duplicates=%d want %+v", received, counts, duplicates, w)
	}
}
