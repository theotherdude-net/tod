package collect

import (
	"encoding/json"
	"net/netip"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/google/uuid"
)

func fixture(t testing.TB) (time.Time, []Binding) {
	t.Helper()
	var f struct {
		ReceivedAt time.Time
		Bindings   map[string]struct {
			ID, Tenant, Site, Device uuid.UUID
			Address                  netip.Addr
			Revision                 int64
		}
	}
	raw, err := os.ReadFile("testdata/replay.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	var bindings []Binding
	for _, method := range []string{"agent", "vpn"} {
		b := f.Bindings[method]
		bindings = append(bindings, Binding{ID: b.ID, TenantID: b.Tenant, SiteID: b.Site, DeviceID: b.Device, Address: b.Address, Revision: b.Revision, Path: method, Listener: "first", Protocol: "syslog", Enabled: true})
	}
	return f.ReceivedAt, bindings
}

func assigned(t testing.TB, now time.Time, rows []Binding) *Sources {
	t.Helper()
	s, err := NewSources("test-1", now, now.Add(time.Minute), rows)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func ingress(now time.Time, b Binding) Path {
	return Path{Now: now, Collector: "test-1", Kind: b.Path, Listener: b.Listener, Protocol: b.Protocol, Verified: true, TenantID: b.TenantID, SiteID: b.SiteID, DeviceID: b.DeviceID}
}

func TestResolve(t *testing.T) {
	now, rows := fixture(t)
	sources := assigned(t, now, rows)
	for _, b := range rows {
		path := ingress(now, b)
		if got := Resolve(path, b.Address, sources); got.Binding != b || got.Method != b.Path || got.Reason != "" {
			t.Fatal(got)
		}
		for _, tc := range []struct {
			name   string
			change func(*Path)
			reason string
		}{
			{"not authenticated", func(p *Path) { p.Verified = false }, "unverified"},
			{"wrong collector", func(p *Path) { p.Collector = "other" }, "unknown"},
			{"wrong listener", func(p *Path) { p.Listener = "other" }, "unknown"},
			{"wrong protocol", func(p *Path) { p.Protocol = "trap" }, "unknown"},
			{"unknown ingress", func(p *Path) { p.Kind = "unknown" }, "unknown"},
			{"expired", func(p *Path) { p.Now = now.Add(time.Minute) }, "stale"},
			{"before issue", func(p *Path) { p.Now = now.Add(-time.Second) }, "stale"},
			{"wrong tenant", func(p *Path) { p.TenantID = uuid.Nil }, "unverified"},
			{"wrong site", func(p *Path) { p.SiteID = uuid.Nil }, "unverified"},
			{"wrong target", func(p *Path) { p.DeviceID = uuid.Nil }, "unverified"},
		} {
			p := path
			tc.change(&p)
			if got := Resolve(p, b.Address, sources); got != (Match{Reason: tc.reason}) {
				t.Errorf("%s %s: %+v", b.Path, tc.name, got)
			}
		}
		if Resolve(path, b.Address, nil).Reason != "stale" {
			t.Fatal("missing snapshot")
		}
		if Resolve(path, netip.MustParseAddr("192.0.2.2"), sources).Reason != "unknown" {
			t.Fatal("unknown address")
		}
	}
	rows[0].Enabled = false
	if got := Resolve(ingress(now, rows[0]), rows[0].Address, assigned(t, now, rows)); got != (Match{Reason: "unknown"}) {
		t.Fatal("revoked match")
	}
}

func TestShuffledSourcesSameResult(t *testing.T) {
	now, rows := fixture(t)
	before := assigned(t, now, rows)
	slices.Reverse(rows)
	after := assigned(t, now, rows)
	for _, b := range rows {
		p := ingress(now, b)
		if Resolve(p, b.Address, before) != Resolve(p, b.Address, after) {
			t.Fatal("order changed ownership")
		}
	}
}

func TestAmbiguousAddressUnmatched(t *testing.T) {
	now, rows := fixture(t)
	for i := range rows {
		rows[i].Path = "local"
	}
	path := ingress(now, rows[0])
	for range 2 {
		if Resolve(path, rows[0].Address, assigned(t, now, rows)) != (Match{Reason: "ambiguous"}) {
			t.Fatal("shared local path matched")
		}
		slices.Reverse(rows)
	}
}

func TestPrivateAddressNeedsBindingWithTwoTenants(t *testing.T) {
	now, rows := fixture(t)
	for i := range rows {
		rows[i].Path = "local"
	}
	rows[1].Listener = "second"
	for _, b := range rows {
		path := Path{Now: now, Collector: "test-1", Kind: "local", Listener: b.Listener, Protocol: "syslog", Verified: true}
		if got := Resolve(path, b.Address, assigned(t, now, rows)); got.Method != "bound" || got.Binding != b {
			t.Fatal(got)
		}
		path.Verified = false
		if Resolve(path, b.Address, assigned(t, now, rows)).Reason != "unverified" {
			t.Fatal("unrestricted listener")
		}
	}
}

func TestBridgeGatewayUnmatched(t *testing.T) {
	now, rows := fixture(t)
	rows[0].Path = "local"
	path := ingress(now, rows[0])
	path.Hidden = true
	if Resolve(path, rows[0].Address, assigned(t, now, rows)) != (Match{Reason: "hidden"}) {
		t.Fatal("gateway accepted")
	}
}

func TestInvalidSnapshot(t *testing.T) {
	now, rows := fixture(t)
	for _, ttl := range []time.Duration{0, 61 * time.Second} {
		if _, err := NewSources("test-1", now, now.Add(ttl), rows); err == nil {
			t.Fatal("invalid expiry")
		}
	}
	rows[0].Revision = 0
	if _, err := NewSources("test-1", now, now.Add(time.Minute), rows); err == nil {
		t.Fatal("zero revision")
	}
}

func BenchmarkResolveFleet(b *testing.B) {
	now, rows := fixture(b)
	for i := 2; i < 1000; i++ {
		row := rows[i%2]
		row.ID = uuid.UUID{6: 0x40, 8: 0x80, 14: byte(i >> 8), 15: byte(i)}
		row.DeviceID = row.ID
		row.Listener = row.ID.String()
		rows = append(rows, row)
	}
	sources := assigned(b, now, rows)
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		row := rows[i%len(rows)]
		if Resolve(ingress(now, row), row.Address, sources).Binding.ID != row.ID {
			b.Fatal(i)
		}
	}
}

// unusable are sender addresses no datagram can be attributed to.
var unusable = []string{"169.254.10.10", "fe80::1", "fe80::1%eth0", "255.255.255.255", "127.0.0.1", "::1", "0.0.0.0", "224.0.0.1", "ff02::1"}

// One assignment with such an address is left out. Every other one still matches.
func TestAnUnusableAddressLeavesTheOtherAssignmentsWorking(t *testing.T) {
	now, rows := fixture(t)
	want := assigned(t, now, rows)
	for _, address := range unusable {
		bad := rows[0]
		bad.ID, bad.DeviceID, bad.Path, bad.Address = uuid.New(), uuid.New(), "local", netip.MustParseAddr(address)
		for _, with := range [][]Binding{{bad, rows[0], rows[1]}, {rows[0], bad, rows[1]}, {rows[0], rows[1], bad}} {
			s, err := NewSources("test-1", now, now.Add(time.Minute), with)
			if err != nil || len(s.skipped) != 1 || s.skipped[0] != bad.ID {
				t.Fatalf("%s: %v, left out %v", address, err, s.skipped)
			}
			for _, b := range rows {
				if got := Resolve(ingress(now, b), b.Address, s); got.Binding != b || got != Resolve(ingress(now, b), b.Address, want) {
					t.Errorf("%s: %+v", address, got)
				}
			}
			// The row itself matches nothing, from its own address or without the zone, and is given no allowance.
			for _, from := range []netip.Addr{bad.Address, bad.Address.WithZone("")} {
				if got := Resolve(ingress(now, bad), from, s); got != (Match{Reason: "unknown"}) {
					t.Errorf("%s from %s: %+v", address, from, got)
				}
			}
			var limit Limiter
			limit.Assign(s)
			if limit.Allow(bad.TenantID.String(), bad.DeviceID.String(), now) || !limit.Allow(rows[0].TenantID.String(), rows[0].DeviceID.String(), now) {
				t.Errorf("%s: allowance", address)
			}
		}
		// Its ID is still taken: a second row under the same ID is a broken snapshot, as before.
		twin := rows[1]
		twin.ID = bad.ID
		if _, err := NewSources("test-1", now, now.Add(time.Minute), []Binding{bad, rows[0], twin}); err == nil {
			t.Errorf("%s: a repeated ID was accepted", address)
		}
		if _, err := NewSources("test-1", now, now.Add(time.Minute), []Binding{rows[0], twin, bad}); err == nil {
			t.Errorf("%s: a repeated ID was accepted", address)
		}
	}
}

// Two assignments for one sender match nothing, with or without a left-out row beside them.
func TestAnUnusableAddressDoesNotSettleAnAmbiguousSender(t *testing.T) {
	now, rows := fixture(t)
	for i := range rows {
		rows[i].Path = "local"
	}
	for _, address := range unusable {
		bad := rows[0]
		bad.ID, bad.Address = uuid.New(), netip.MustParseAddr(address)
		for _, with := range [][]Binding{{bad, rows[0], rows[1]}, {rows[0], bad, rows[1]}, {rows[1], rows[0], bad}} {
			s, err := NewSources("test-1", now, now.Add(time.Minute), with)
			if err != nil {
				t.Fatalf("%s: %v", address, err)
			}
			if got := Resolve(ingress(now, rows[0]), rows[0].Address, s); got != (Match{Reason: "ambiguous"}) {
				t.Errorf("%s: %+v", address, got)
			}
		}
	}
}

// A zone is not part of where a datagram comes from. A row that names another
// organization's sender with a zone added is left out, and that sender then
// matches nothing: leaving the row out must not hand the sender to the other row.
func TestALeftOutRowCannotMakeAMatch(t *testing.T) {
	now, rows := fixture(t)
	mine, theirs := rows[0], rows[1]
	if mine.TenantID == theirs.TenantID {
		t.Fatal("the fixture's assignments share an organization")
	}
	mine.Path, mine.Address = "local", netip.MustParseAddr("2001:db8::1")
	theirs.Path, theirs.Listener, theirs.Address = "local", mine.Listener, netip.MustParseAddr("2001:db8::1%eth0")
	for _, with := range [][]Binding{{mine, theirs}, {theirs, mine}} {
		s, err := NewSources("test-1", now, now.Add(time.Minute), with)
		if err != nil {
			t.Fatal(err)
		}
		if len(s.skipped) != 1 || s.skipped[0] != theirs.ID {
			t.Errorf("left out %v", s.skipped)
		}
		for _, from := range []netip.Addr{mine.Address, theirs.Address} {
			for _, b := range with {
				if got := Resolve(ingress(now, b), from, s); got.Binding.ID != uuid.Nil || got.Reason == "" {
					t.Errorf("from %s: %+v", from, got)
				}
			}
		}
		if got := Resolve(ingress(now, mine), mine.Address, s); got != (Match{Reason: "ambiguous"}) {
			t.Errorf("%+v", got)
		}
	}
	// Alone, the row with the zone is not an assignment for the plain address either.
	s, err := NewSources("test-1", now, now.Add(time.Minute), []Binding{theirs})
	if err != nil {
		t.Fatal(err)
	}
	for _, from := range []netip.Addr{mine.Address, theirs.Address} {
		if got := Resolve(ingress(now, theirs), from, s); got.Binding.ID != uuid.Nil || got.Reason == "" {
			t.Errorf("alone, from %s: %+v", from, got)
		}
	}
	// The same for an IPv4 sender written inside an IPv6 address with a zone.
	mine.Address, theirs.Address = netip.MustParseAddr("192.0.2.9"), netip.MustParseAddr("::ffff:192.0.2.9%eth0")
	s, err = NewSources("test-1", now, now.Add(time.Minute), []Binding{theirs, mine})
	if err != nil {
		t.Fatal(err)
	}
	if got := Resolve(ingress(now, mine), mine.Address, s); got != (Match{Reason: "ambiguous"}) {
		t.Errorf("%+v", got)
	}
	// A row that is switched off claims nothing, with a zone as without one.
	theirs.Enabled = false
	s, err = NewSources("test-1", now, now.Add(time.Minute), []Binding{theirs, mine})
	if err != nil {
		t.Fatal(err)
	}
	if got := Resolve(ingress(now, mine), mine.Address, s); got.Binding != mine || len(s.skipped) != 0 {
		t.Errorf("%+v", got)
	}
}

// Everything else that makes a snapshot wrong still refuses all of it.
func TestABrokenAssignmentStillRefusesTheSnapshot(t *testing.T) {
	now, rows := fixture(t)
	for name, change := range map[string]func(*Binding){
		"no id":           func(b *Binding) { b.ID = uuid.Nil },
		"repeated id":     func(b *Binding) { b.ID = rows[1].ID },
		"no organization": func(b *Binding) { b.TenantID = uuid.Nil },
		"no device":       func(b *Binding) { b.DeviceID = uuid.Nil },
		"no revision":     func(b *Binding) { b.Revision = 0 },
		"no listener":     func(b *Binding) { b.Listener = "" },
		"no address":      func(b *Binding) { b.Address = netip.Addr{} },
		"protocol":        func(b *Binding) { b.Protocol = "netconf" },
		"path":            func(b *Binding) { b.Path = "wan" },
		"agent, no site":  func(b *Binding) { b.Path, b.SiteID = "agent", uuid.Nil },
	} {
		bad := rows[0]
		change(&bad)
		if _, err := NewSources("test-1", now, now.Add(time.Minute), []Binding{bad, rows[1]}); err == nil {
			t.Errorf("%s was accepted", name)
		}
	}
}
