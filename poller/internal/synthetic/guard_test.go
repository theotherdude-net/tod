package synthetic

import (
	"errors"
	"net/netip"
	"strings"
	"testing"
)

// The deny list a compose installation would carry, plus one IPv6 range.
const testDeny = "172.30.250.0/24, 2001:db8:5e::/48"

var (
	ownTunnel   = netip.MustParsePrefix("10.10.7.0/24")
	testAttache = []netip.Prefix{netip.MustParsePrefix("192.0.2.64/26")}
)

func testGuard(t *testing.T) *Guard {
	t.Helper()
	g := NewGuard(testDeny, testAttache)
	if err := g.Allowed(netip.MustParseAddr("203.0.113.10"), netip.Prefix{}); err != nil {
		t.Fatalf("test guard refuses a public address: %v", err)
	}
	return g
}

func TestAllowedRefusesEveryClass(t *testing.T) {
	g := testGuard(t)
	cases := []struct{ class, ip string }{
		{"loopback v4", "127.0.0.1"},
		{"loopback v4 high", "127.255.255.254"},
		{"loopback v6", "::1"},
		{"unspecified v4", "0.0.0.0"},
		{"this network v4", "0.1.2.3"},
		{"unspecified v6", "::"},
		{"link-local v4", "169.254.10.20"},
		{"metadata v4", "169.254.169.254"},
		{"link-local v6", "fe80::1"},
		{"link-local v6 top", "febf::1"},
		{"metadata v6", "fd00:ec2::254"},
		{"multicast v4", "224.0.0.251"},
		{"multicast v4 top", "239.255.255.250"},
		{"broadcast v4", "255.255.255.255"},
		{"multicast v6", "ff02::1"},
		{"multicast v6 global", "ff0e::1"},
		{"service network", "172.30.250.5"},
		{"service network v6", "2001:db8:5e::5"},
		{"attached network", "192.0.2.70"},
		{"another organization's tunnel", "10.10.8.2"},
		{"tunnel gateway of another organization", "10.10.0.1"},

		{"mapped loopback", "::ffff:127.0.0.1"},
		{"mapped metadata", "::ffff:169.254.169.254"},
		{"mapped service network", "::ffff:172.30.250.5"},
		{"mapped other tunnel", "::ffff:10.10.8.2"},
		{"mapped multicast", "::ffff:224.0.0.1"},
		{"mapped unspecified", "::ffff:0.0.0.0"},
		{"compatible loopback", "::127.0.0.1"},
		{"compatible metadata", "::169.254.169.254"},
		{"translated loopback", "::ffff:0:127.0.0.1"},
		{"translated service network", "::ffff:0:172.30.250.5"},
		{"NAT64 loopback", "64:ff9b::127.0.0.1"},
		{"NAT64 metadata", "64:ff9b::169.254.169.254"},
		{"NAT64 service network", "64:ff9b::172.30.250.5"},
		{"NAT64 other tunnel", "64:ff9b::10.10.8.2"},
		{"6to4 loopback", "2002:7f00:0001::1"},
		{"6to4 metadata", "2002:a9fe:a9fe::1"},
		{"6to4 service network", "2002:ac1e:fa05::1"},
		{"Teredo server loopback", "2001:0:7f00:1::1"},
		{"Teredo server metadata", "2001:0:a9fe:a9fe::1"},
		// The Teredo client address is stored with every bit inverted.
		{"Teredo client loopback", "2001:0:cb00:710a:0:0:80ff:fffe"},
		{"Teredo client metadata", "2001:0:cb00:710a:0:0:5601:5601"},
		{"Teredo client service network", "2001:0:cb00:710a:0:0:53e1:05fa"},
		{"ISATAP loopback", "2001:db8::5efe:127.0.0.1"},
		{"ISATAP metadata global bit", "2001:db8::200:5efe:169.254.169.254"},

		// The local-use translation prefix is refused whole, whatever it carries.
		{"local NAT64 loopback", "64:ff9b:1::7f00:1"},
		{"local NAT64 other tunnel", "64:ff9b:1::a0a:802"},
		{"local NAT64 service network", "64:ff9b:1::ac1e:fa05"},
		{"local NAT64 public", "64:ff9b:1::cb00:710a"},
		{"local NAT64 own tunnel", "64:ff9b:1::a0a:702"},
		{"local NAT64 top", "64:ff9b:1:ffff:ffff:ffff:ffff:ffff"},

		{"reserved v4", "240.0.0.1"},
		{"reserved v4 top", "255.255.255.254"},
		{"mapped reserved v4", "::ffff:250.1.2.3"},
		{"NAT64 reserved v4", "64:ff9b::240.0.0.1"},
		{"metadata outside link-local, first", "100.100.100.200"},
		{"metadata outside link-local, second", "192.0.0.192"},
		{"metadata outside link-local, third", "168.63.129.16"},
		{"mapped metadata outside link-local", "::ffff:100.100.100.200"},
		{"NAT64 metadata outside link-local", "64:ff9b::168.63.129.16"},
		{"6to4 metadata outside link-local", "2002:c000:00c0::1"},

		// Two unique-local ranges that hosting providers use for instance metadata, whole.
		{"metadata v6 neighbour", "fd00:ec2::253"},
		{"metadata v6 range", "fd00:ec2::123"},
		{"metadata v6 range top", "fd00:ec2:ffff:ffff:ffff:ffff:ffff:ffff"},
		{"second metadata v6 range", "fd20:ce::254"},
		{"second metadata v6 range, another host", "fd20:ce::1"},
		{"second metadata v6 range top", "fd20:ce:ffff::1"},

		{"zoned link-local", "fe80::1%eth0"},
		{"zoned global", "2001:db8::1%eth0"},
	}
	for _, c := range cases {
		t.Run(c.class, func(t *testing.T) {
			ip, err := netip.ParseAddr(c.ip)
			if err != nil {
				t.Fatalf("fixture: %v", err)
			}
			err = g.Allowed(ip, ownTunnel)
			var refused *Refused
			if !errors.As(err, &refused) {
				t.Fatalf("%s (%s) was allowed, error %v", c.class, c.ip, err)
			}
			if refused.Reason == "" {
				t.Fatal("refusal carries no reason")
			}
		})
	}
	if g.Allowed(netip.Addr{}, ownTunnel) == nil {
		t.Fatal("the zero address was allowed")
	}
}

func TestAllowedAcceptsOrdinaryTargets(t *testing.T) {
	g := testGuard(t)
	for _, ip := range []string{
		"203.0.113.10", "198.51.100.1", "192.0.2.10", // outside the attached /26
		"192.168.88.1", "10.0.0.1", "172.16.0.1", "172.30.249.1", "172.30.251.1",
		"10.9.255.255", "10.11.0.1", // either side of the tunnel space
		"10.10.7.2", "::ffff:10.10.7.2", "64:ff9b::10.10.7.2", // the check's own tunnel
		"2001:db8::1", "2001:db8:5d::1", "fd12:3456::1",
		"::ffff:203.0.113.10", "64:ff9b::203.0.113.10", "2002:cb00:710a::1",
		"100.64.0.1", "100.100.100.199", "100.100.100.201", "192.0.0.191", "168.63.129.17",
		"64:ff9b:0:1::1", "64:ff9b:2::1", // either side of the local-use translation prefix
		"fd00:ec1:ffff::1", "fd00:ec3::1", "fd20:cd:ffff::1", "fd20:cf::1", // either side of the metadata ranges
	} {
		if err := g.Allowed(netip.MustParseAddr(ip), ownTunnel); err != nil {
			t.Errorf("%s refused: %v", ip, err)
		}
	}
}

func TestAllowedTunnelNeedsTheOwnSubnet(t *testing.T) {
	g := testGuard(t)
	inside := netip.MustParseAddr("10.10.7.2")
	for name, own := range map[string]netip.Prefix{
		"no tunnel":               {},
		"another subnet":          netip.MustParsePrefix("10.10.8.0/24"),
		"the whole tunnel space":  netip.MustParsePrefix("10.10.0.0/16"),
		"everything":              netip.MustParsePrefix("0.0.0.0/0"),
		"wider than one subnet":   netip.MustParsePrefix("10.10.6.0/23"),
		"outside the tunnel":      netip.MustParsePrefix("10.0.0.0/8"),
		"not on its network base": netip.MustParsePrefix("10.10.8.7/24"),
	} {
		if err := g.Allowed(inside, own); err == nil {
			t.Errorf("own=%q (%s): a tunnel address was allowed", own, name)
		}
	}
	// A subnet stored with host bits still names one /24, as the backend reads it.
	if err := g.Allowed(inside, netip.MustParsePrefix("10.10.7.1/24")); err != nil {
		t.Errorf("own subnet with host bits refused: %v", err)
	}
	// The deny list wins over the own subnet.
	strict := NewGuard("10.10.7.0/25", testAttache)
	if strict.Allowed(inside, ownTunnel) == nil {
		t.Error("the deny list did not win over the own tunnel subnet")
	}
}

// A runner that holds the tunnel interface itself is attached to the whole tunnel space.
// An attached network is always refused, so such a runner checks no tunnel address at all.
func TestAttachedNetworkWinsOverTheOwnTunnel(t *testing.T) {
	g := NewGuard(testDeny, []netip.Prefix{netip.MustParsePrefix("10.10.0.1/16")})
	if g.Allowed(netip.MustParseAddr("10.10.7.2"), ownTunnel) == nil {
		t.Error("an address on an attached network was allowed because it is in the own tunnel")
	}
	if err := g.Allowed(netip.MustParseAddr("203.0.113.10"), ownTunnel); err != nil {
		t.Errorf("a public address was refused: %v", err)
	}
}

// Two organizations, every address of the shared tunnel space: each reaches its own subnet
// and nothing else in the space, and an organization whose subnet could not be read reaches
// none of it.
func TestTwoOrganizationsReachOnlyTheirOwnTunnel(t *testing.T) {
	g := testGuard(t)
	first, second := netip.MustParsePrefix("10.10.7.0/24"), netip.MustParsePrefix("10.10.8.0/24")
	var reached [3]int
	for ip := tunnelSpace.Addr(); tunnelSpace.Contains(ip); ip = ip.Next() {
		for i, own := range []netip.Prefix{first, second, {}} {
			err := g.Allowed(ip, own)
			if want := own.IsValid() && own.Contains(ip); want != (err == nil) {
				t.Fatalf("own=%v address=%v: allowed=%v, want %v", own, ip, err == nil, want)
			}
			if err == nil {
				reached[i]++
			}
		}
	}
	if reached != [3]int{256, 256, 0} {
		t.Fatalf("addresses reached in the tunnel space = %v, want 256, 256 and none", reached)
	}
}

func TestGuardFailsClosedWithoutConfiguration(t *testing.T) {
	public := netip.MustParseAddr("203.0.113.10")
	guards := map[string]*Guard{
		"nil guard":        nil,
		"zero guard":       {},
		"unset":            NewGuard("", testAttache),
		"blank":            NewGuard(" , ", testAttache),
		"not a network":    NewGuard("172.30.250.0/24,tod", testAttache),
		"bad prefix":       NewGuard("172.30.250.0/33", testAttache),
		"zoned address":    NewGuard("fe80::1%eth0", testAttache),
		"bad attached net": NewGuard("172.30.250.0/24", []netip.Prefix{{}}),
		// Every host has at least a loopback network, so none means they were not read.
		"no attached nets":    NewGuard("172.30.250.0/24", nil),
		"empty attached nets": NewGuard("172.30.250.0/24", []netip.Prefix{}),
	}
	for name, g := range guards {
		var refused *Refused
		if err := g.Allowed(public, netip.Prefix{}); !errors.As(err, &refused) {
			t.Errorf("%s: a public address was allowed, error %v", name, err)
		}
	}
}

func TestGuardDenyListNormalizes(t *testing.T) {
	// Host bits and IPv4-mapped spellings in the list still deny the network.
	// A bare address is one host, and empty items are skipped, as the API reads the same list.
	g := NewGuard("172.30.250.9/24,::ffff:198.51.100.0/120,,203.0.113.99", testAttache)
	for _, ip := range []string{"172.30.250.200", "198.51.100.77", "::ffff:198.51.100.77", "203.0.113.99"} {
		if g.Allowed(netip.MustParseAddr(ip), netip.Prefix{}) == nil {
			t.Errorf("%s allowed", ip)
		}
	}
	if err := g.Allowed(netip.MustParseAddr("198.51.101.1"), netip.Prefix{}); err != nil {
		t.Errorf("neighbour refused: %v", err)
	}
}

func FuzzAllowedEmbedded(f *testing.F) {
	g := NewGuard(testDeny, testAttache)
	for _, seed := range []string{"127.0.0.1", "169.254.169.254", "172.30.250.5", "10.10.8.2", "224.0.0.1", "0.0.0.0"} {
		f.Add(seed, uint8(0))
	}
	f.Fuzz(func(t *testing.T, raw string, form uint8) {
		v4, err := netip.ParseAddr(raw)
		if err != nil || !v4.Is4() || g.Allowed(v4, ownTunnel) == nil {
			return
		}
		// Whatever is refused as IPv4 must be refused in every IPv6 spelling that carries it.
		b := v4.As4()
		var six [16]byte
		switch form % 7 {
		case 0: // mapped
			six[10], six[11] = 0xff, 0xff
			copy(six[12:], b[:])
		case 1: // compatible
			copy(six[12:], b[:])
		case 2: // translated
			six[8], six[9] = 0xff, 0xff
			copy(six[12:], b[:])
		case 3: // NAT64
			six[1], six[2], six[3] = 0x64, 0xff, 0x9b
			copy(six[12:], b[:])
		case 4: // 6to4
			six[0], six[1] = 0x20, 0x02
			copy(six[2:], b[:])
		case 5: // Teredo server
			six[0], six[1] = 0x20, 0x01
			copy(six[4:], b[:])
		case 6: // Teredo client, inverted
			six[0], six[1] = 0x20, 0x01
			six[4], six[5], six[6], six[7] = 203, 0, 113, 10
			for i := range b {
				six[12+i] = ^b[i]
			}
		}
		if ip := netip.AddrFrom16(six); g.Allowed(ip, ownTunnel) == nil {
			t.Fatalf("%s is refused but %s is allowed", v4, ip)
		}
	})
}

// When no check can run, the guard says which of its inputs is at fault, for the log.
func TestGuardSaysWhatIsWrong(t *testing.T) {
	for want, g := range map[string]*Guard{
		"is not set":                   NewGuard(" , ", testAttache),
		`"172.30.250.0/255.255.255.0"`: NewGuard("172.30.250.0/24, 172.30.250.0/255.255.255.0", testAttache),
		`"fe80::1%eth0"`:               NewGuard("fe80::1%eth0", testAttache),
		"own networks":                 NewGuard("172.30.250.0/24", nil),
	} {
		if !strings.Contains(g.Fault(), want) {
			t.Errorf("fault %q does not say %s", g.Fault(), want)
		}
	}
	var none *Guard
	if testGuard(t).Fault() != "" || none.Fault() == "" || (&Guard{}).Fault() == "" {
		t.Error("a ready guard reports a fault, or one that is not ready reports none")
	}
}
