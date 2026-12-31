package collect

import (
	"net/netip"
	"slices"
	"testing"
	"time"

	"github.com/google/uuid"
)

// One organization reaches a device on 192.0.2.21 at each of two sites, one through an
// agent and one through the tunnel. A second organization has the same address behind its
// own agent. Nothing but the authenticated path tells the three senders apart.
func TestOneAddressInTwoSitesIsolation(t *testing.T) {
	now := time.Date(2026, 12, 1, 12, 0, 0, 0, time.UTC)
	address := netip.MustParseAddr("192.0.2.21")
	org, other := uuid.New(), uuid.New()
	for _, protocol := range []string{"syslog", "trap", "flow"} {
		row := func(tenant uuid.UUID, path, listener string) Binding {
			return Binding{ID: uuid.New(), TenantID: tenant, SiteID: uuid.New(), DeviceID: uuid.New(), Revision: 1,
				Path: path, Listener: listener, Protocol: protocol, Address: address, Enabled: true}
		}
		// The agent and the tunnel share a listener name, so only the path differs.
		rows := []Binding{row(org, "agent", "first"), row(org, "vpn", "first"), row(other, "agent", "second")}
		for range 2 {
			sources := assigned(t, now, rows)
			for i, b := range rows {
				if got := Resolve(ingress(now, b), address, sources); got != (Match{Binding: b, Method: b.Path}) {
					t.Fatalf("%s %s: %+v", protocol, b.Path, got)
				}
				// The same datagram arriving with another sender's identity is refused: a path
				// that says the other site, the other device or the other organization.
				for j, wrong := range rows {
					if i == j {
						continue
					}
					for name, change := range map[string]func(*Path){
						"site":         func(p *Path) { p.SiteID = wrong.SiteID },
						"device":       func(p *Path) { p.DeviceID = wrong.DeviceID },
						"organization": func(p *Path) { p.TenantID = wrong.TenantID },
						"all three": func(p *Path) {
							p.TenantID, p.SiteID, p.DeviceID = wrong.TenantID, wrong.SiteID, wrong.DeviceID
						},
					} {
						if name == "organization" && wrong.TenantID == b.TenantID {
							continue
						}
						p := ingress(now, b)
						change(&p)
						if got := Resolve(p, address, sources); got != (Match{Reason: "unverified"}) {
							t.Errorf("%s %s as %s of row %d: %+v", protocol, b.Path, name, j, got)
						}
					}
				}
			}
			// The address alone, on a listener no assignment names, belongs to nobody.
			local := Path{Now: now, Collector: "test-1", Kind: "local", Listener: "first", Protocol: protocol, Verified: true}
			if got := Resolve(local, address, sources); got != (Match{Reason: "unknown"}) {
				t.Errorf("%s local: %+v", protocol, got)
			}
			slices.Reverse(rows)
		}
	}
}
