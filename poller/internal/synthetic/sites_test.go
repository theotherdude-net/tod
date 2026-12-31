package synthetic

import (
	"context"
	"errors"
	"go/parser"
	"go/token"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"
)

const (
	orgA = "00000000-0000-4000-8000-0000000000a1"
	orgB = "00000000-0000-4000-8000-0000000000b1"
)

// Site networks behind a tunnel peer, as the API's TOD_VPN_SITE_ROUTES allots them. The
// second organization's list overlaps the first one's on purpose.
const testSites = `{
  "00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/24", "2001:db8:a::/48"],
  "00000000-0000-4000-8000-0000000000b1": ["203.0.113.128/25", "198.51.100.128/25", "2001:db8:b::/48", "172.30.250.0/24"]
}`

func siteGuard(t *testing.T, table string) *Guard {
	t.Helper()
	g := NewGuard(testDeny, testAttache).WithSiteRoutes(table)
	if err := g.AllowedFor(netip.MustParseAddr("203.0.113.10"), orgA, netip.Prefix{}); err != nil {
		t.Fatalf("a public address is refused: %v", err)
	}
	return g
}

func TestASiteNetworkIsReachedByItsOwnOrganizationOnly(t *testing.T) {
	g := siteGuard(t, testSites)
	for _, c := range []struct {
		org, ip string
		allowed bool
	}{
		{orgA, "198.51.100.5", true},
		{orgB, "198.51.100.5", false},
		{orgB, "203.0.113.133", true},
		{orgA, "203.0.113.133", false},
		// Where two allocations overlap, the address is nobody's to check.
		{orgA, "198.51.100.200", false},
		{orgB, "198.51.100.200", false},
		{orgA, "2001:db8:a::1", true},
		{orgB, "2001:db8:a::1", false},
		{orgB, "2001:db8:b:ffff::1", true},
		{orgA, "2001:db8:b:ffff::1", false},
		// The same addresses carried inside IPv6.
		{orgA, "::ffff:203.0.113.133", false},
		{orgB, "::ffff:203.0.113.133", true},
		{orgA, "64:ff9b::203.0.113.133", false},
		{orgB, "64:ff9b::203.0.113.133", true},
		{orgA, "2002:cb00:7185::1", false},
		// A private address that nobody was allotted is as open as before.
		{orgA, "192.0.2.1", true},
		{orgB, "172.16.5.5", true}, // private (RFC 1918), in nobody's list
		// An allotted network that is also reserved stays reserved, for its owner too.
		{orgB, "172.30.250.5", false},
		// An organization the table does not know, and a caller that names none.
		{"00000000-0000-4000-8000-0000000000c1", "198.51.100.5", false},
		{"", "203.0.113.133", false},
		// The organization is matched as written in the table, nothing looser.
		{strings.ToUpper(orgA), "198.51.100.5", false},
	} {
		err := g.AllowedFor(netip.MustParseAddr(c.ip), c.org, netip.Prefix{})
		if (err == nil) != c.allowed {
			t.Errorf("org %q to %s: error %v, want allowed=%v", c.org, c.ip, err, c.allowed)
		}
		var refused *Refused
		if err != nil && (!errors.As(err, &refused) || strings.Contains(err.Error(), "0000") || strings.Contains(strings.ToLower(err.Error()), "organization")) {
			t.Errorf("org %q to %s: the refusal says whose it is: %v", c.org, c.ip, err)
		}
	}
	// The older form names no organization, so every allotted network is somebody else's.
	if g.Allowed(netip.MustParseAddr("198.51.100.5"), netip.Prefix{}) == nil {
		t.Error("Allowed let an allotted address through without knowing the organization")
	}
	// The tunnel rule is untouched by the table.
	if err := g.AllowedFor(netip.MustParseAddr("10.10.7.2"), orgA, ownTunnel); err != nil {
		t.Errorf("own tunnel refused: %v", err)
	}
	if g.AllowedFor(netip.MustParseAddr("10.10.8.2"), orgA, ownTunnel) == nil {
		t.Error("another organization's tunnel allowed")
	}
}

// The API reads the same variable. These are the values both sides are tested with, and
// what each makes of them: readable here means readable there.
var siteTableValues = []struct {
	raw      string
	readable bool
	note     string
}{
	{``, true, "unset: no site networks"},
	{`   `, true, "blank: no site networks"},
	{`{}`, true, "empty table"},
	{`{"00000000-0000-4000-8000-0000000000a1": []}`, true, "an organization with none"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/24"]}`, true, ""},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/24", "2001:db8:a::/48"]}`, true, "IPv6"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.7"]}`, true, "a bare address is one host"},
	{`{"some-label": ["198.51.100.0/24"]}`, true, "a key that is no organization's id: allotted to nobody"},
	{`null`, false, "not a table"},
	{`[]`, false, "not a table"},
	{`{`, false, "not JSON"},
	{`{"00000000-0000-4000-8000-0000000000a1": "198.51.100.0/24"}`, false, "a network outside a list"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.7/24"]}`, false, "host bits set"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/33"]}`, false, "no such prefix length"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["site"]}`, false, "not a network"},
	{`{"00000000-0000-4000-8000-0000000000a1": [""]}`, false, "empty item"},
	{`{"00000000-0000-4000-8000-0000000000a1": null}`, false, "no list"},
	{`{"00000000-0000-4000-8000-0000000000a1": [["198.51.100.0/24"]]}`, false, "a list inside the list"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/255.255.255.0"]}`, false, "a dotted mask"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["fe80::1%eth0"]}`, false, "a zone"},
	{`{"00000000-0000-4000-8000-0000000000a1": [5]}`, false, "a number in the list"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/024"]}`, false, "a leading zero in the length"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/+24"]}`, false, "a sign in the length"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/"]}`, false, "no length"},
	{`{"00000000-0000-4000-8000-0000000000a1": [" 198.51.100.0/24"]}`, false, "a space inside the text"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/24 "]}`, false, "a space inside the text"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.051.100.0/24"]}`, false, "a leading zero in the address"},
	{`{"00000000-0000-4000-8000-0000000000a1": {"a": "198.51.100.0/24"}}`, false, "a table inside the table"},
	{`"{}"`, false, "a JSON string"},
	{`5`, false, "a number"},
	{`true`, false, "not a table"},
	{`{} x`, false, "text after the table"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/24"],}`, false, "a trailing comma"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/24"], "00000000-0000-4000-8000-0000000000a1": ["203.0.113.128/25"]}`, false, "an organization listed twice"},
	{` {"00000000-0000-4000-8000-0000000000a1": ["198.51.100.0/24"]} `, true, "spaces around the table"},
	{"{\"00000000-0000-4000-8000-0000000000a1\": [\"198.51.100.0/24\"]}\n", true, "a final line break"},
	{`{"00000000-0000-4000-8000-0000000000A1": ["198.51.100.0/24"]}`, true, "an id in capitals: allotted to nobody"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["::ffff:198.51.100.0/120"]}`, true, "an IPv4 network written as mapped IPv6"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["0.0.0.0/0"]}`, true, "every IPv4 address"},
	{`{"00000000-0000-4000-8000-0000000000a1": ["::/0"]}`, true, "every IPv6 address"},
}

// A check that names no organization is never taken for the owner of a network, even when
// the table holds a network under an empty name.
func TestNoOrganizationOwnsANetworkListedUnderAnEmptyName(t *testing.T) {
	g := siteGuard(t, `{"": ["198.51.100.0/24", "2001:db8:c::/48"]}`)
	for _, text := range []string{"198.51.100.7", "2001:db8:c::7"} {
		ip := netip.MustParseAddr(text)
		if g.Allowed(ip, netip.Prefix{}) == nil || g.AllowedFor(ip, "", netip.Prefix{}) == nil {
			t.Errorf("%s is reached by a check that names no organization", text)
		}
		if g.AllowedFor(ip, orgA, netip.Prefix{}) == nil {
			t.Errorf("%s is reached by an organization it is not listed for", text)
		}
	}
}

// While the table cannot be read, no kind of check sends anything, and each says why.
func TestAnUnreadableSiteTableStopsEveryCheckBeforeAnythingIsSent(t *testing.T) {
	for _, c := range []Check{
		{Kind: "tcp", Target: "203.0.113.10", Port: 443},
		{Kind: "tcp", Target: "svc.example.net", Port: 443},
		{Kind: "http", Target: "http://203.0.113.10/"},
		{Kind: "certificate", Target: "svc.example.net", Port: 443},
		{Kind: "dns", Target: "svc.example.net", Options: Options{Server: "203.0.113.53"}},
		{Kind: "ping", Target: "203.0.113.10"},
	} {
		f := newFake()
		f.name("svc.example.net", "203.0.113.10")
		f.pingErr = errors.New("this test opens no socket")
		c.ID, c.TenantID, c.Timeout = "00000000-0000-4000-8000-0000000000c1", orgA, time.Second
		got := Run(context.Background(), NewGuard(testDeny, testAttache).WithSiteRoutes("{"), c, f)
		if got.State != StateError || got.Detail["reason"] != "The server's table of site networks cannot be read, so no check can run from it." || len(got.Detail) != 1 {
			t.Errorf("%s %s: %s %v", c.Kind, c.Target, got.State, got.Detail)
		}
		if len(f.dials)+len(f.resolves)+len(f.pings) != 0 {
			t.Errorf("%s %s: dials %v, names asked %v, pings %v", c.Kind, c.Target, f.dials, f.resolves, f.pings)
		}
	}
}

// One organization listed twice would otherwise lose the first list without a word.
func TestAnOrganizationListedTwiceMakesTheTableUnreadable(t *testing.T) {
	g := NewGuard(testDeny, testAttache).WithSiteRoutes(`{"` + orgA + `": ["198.51.100.0/24"], "` + orgA + `": ["203.0.113.128/25"]}`)
	if !strings.Contains(g.Fault(), "listed twice") {
		t.Errorf("fault %q", g.Fault())
	}
	if g.AllowedFor(netip.MustParseAddr("198.51.100.7"), orgB, netip.Prefix{}) == nil {
		t.Error("the first list was dropped and its network is open to another organization")
	}
}

func TestSiteTableReading(t *testing.T) {
	every := []string{
		"203.0.113.10", "2001:db8:f::1", // public
		"172.16.5.5",          // private (RFC 1918)
		"100.64.0.1",          // shared address space (RFC 6598)
		"fd12:3456::1",        // unique local IPv6
		"10.10.7.2",           // the organization's own tunnel subnet
		"::ffff:172.16.5.5",   // IPv4-mapped
		"64:ff9b::172.16.5.5", // carried in the NAT64 prefix
	}
	for _, v := range siteTableValues {
		g := NewGuard(testDeny, testAttache).WithSiteRoutes(v.raw)
		if (g.Fault() == "") != v.readable {
			t.Errorf("%q (%s): fault %q, want readable=%v", v.raw, v.note, g.Fault(), v.readable)
			continue
		}
		if v.readable {
			// Of the organization's own or of nobody: the documentation address is open
			// unless the table gives it to someone else.
			if err := g.AllowedFor(netip.MustParseAddr("203.0.113.10"), orgA, ownTunnel); err != nil && !strings.Contains(v.note, "every IPv4") && !strings.Contains(v.note, "capitals") {
				t.Errorf("%q: a public address is refused: %v", v.raw, err)
			}
			continue
		}
		// Nobody's networks are known, so nothing is open, public allotments included.
		for _, ip := range every {
			err := g.AllowedFor(netip.MustParseAddr(ip), orgA, ownTunnel)
			if err == nil {
				t.Errorf("%q (%s): %s allowed although the table cannot be read", v.raw, v.note, ip)
			} else if err.Error() != "The server's table of site networks cannot be read, so no check can run from it." {
				t.Errorf("%q: refusal of %s does not say why: %v", v.raw, ip, err)
			}
		}
		if !v.readable && !strings.Contains(g.Fault(), "site networks") {
			t.Errorf("%q: fault %q does not name the table", v.raw, g.Fault())
		}
	}
	// A guard that was never ready stays refused whatever the table says.
	if g := NewGuard("", testAttache).WithSiteRoutes(testSites); g.AllowedFor(netip.MustParseAddr("203.0.113.10"), orgA, ownTunnel) == nil {
		t.Error("the table made an unconfigured guard ready")
	}
	var none *Guard
	if none.WithSiteRoutes(testSites).AllowedFor(netip.MustParseAddr("203.0.113.10"), orgA, ownTunnel) == nil {
		t.Error("a nil guard allowed an address")
	}
}

// Through a whole run: the organization of the check decides, by address and by name, and
// nothing is dialled when it is refused.
func TestRunKeepsOrganizationsOutOfEachOthersSiteNetworks(t *testing.T) {
	port, hits := victim(t)
	g := siteGuard(t, testSites)
	check := func(org, target string) (Result, *fakeNet) {
		f := newFake()
		f.name("site.example.net", "203.0.113.133")
		for _, ip := range []string{"198.51.100.5", "203.0.113.133"} {
			f.routes[netip.MustParseAddrPort(ip+":"+strconv.Itoa(port))] = "127.0.0.1:" + strconv.Itoa(port)
		}
		c := Check{ID: "00000000-0000-4000-8000-0000000000c1", TenantID: org, Kind: "tcp", Target: target, Port: port, Timeout: 2 * time.Second}
		return Run(context.Background(), g, c, f), f
	}
	if r, f := check(orgB, "203.0.113.133"); r.State != "ok" || len(f.dialed()) != 1 {
		t.Fatalf("own site network: state %q detail %v dialled %v", r.State, r.Detail, f.dialed())
	}
	if r, f := check(orgB, "site.example.net"); r.State != "ok" || len(f.dialed()) != 1 {
		t.Fatalf("own site network by name: state %q detail %v", r.State, r.Detail)
	}
	seen := settled(hits, 2)
	r, f := check(orgA, "203.0.113.133")
	if r.State != "error" || r.Detail["reason"] != reasonGeneral || len(f.dialed()) != 0 {
		t.Fatalf("another organization's site network: state %q detail %v dialled %v", r.State, r.Detail, f.dialed())
	}
	r, f = check(orgA, "site.example.net")
	if r.State != "fail" || r.Detail["reason"] != reasonName || len(f.dialed()) != 0 {
		t.Fatalf("another organization's site network by name: state %q detail %v dialled %v", r.State, r.Detail, f.dialed())
	}
	if quiet(hits) != seen {
		t.Fatalf("a refused check reached the target: %d connections, %d before", hits.Load(), seen)
	}
}

// The production dialer asks the guard again when the socket connects, for the same
// organization, so the rule holds whatever led to the dial.
func TestProductionDialerKeepsSiteNetworksApartAtConnect(t *testing.T) {
	g := siteGuard(t, testSites)
	other := netip.MustParseAddrPort("203.0.113.133:9")
	var refused *Refused
	// Were the guard to let one through, the attempt ends in a second.
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	for _, network := range []string{"tcp", "udp"} {
		if _, err := NewNetDialer(g, orgA, netip.Prefix{}).Dial(ctx, network, other); !errors.As(err, &refused) {
			t.Fatalf("%s dial into another organization's site network: %v", network, err)
		}
	}
	if _, err := NewNetDialer(g, orgA, netip.Prefix{}).Ping(ctx, other.Addr()); !errors.As(err, &refused) {
		t.Fatalf("ping socket for another organization's site network: %v", err)
	}
	// For the owner the guard lets the connection go ahead; what comes back is the network's
	// answer, not a refusal. Nothing listens there, and no route is needed for a UDP socket.
	conn, err := NewNetDialer(g, orgB, netip.Prefix{}).Dial(ctx, "udp", other)
	if errors.As(err, &refused) {
		t.Fatalf("the owner was refused: %v", err)
	}
	if conn != nil {
		_ = conn.Close()
	}
}

// The poller is given two settings for checks and reads no other.
func TestTheRunnerReadsTwoSettingsFromItsEnvironment(t *testing.T) {
	var read []string
	files, _ := filepath.Glob("*.go")
	for _, path := range files {
		if strings.HasSuffix(path, "_test.go") {
			continue
		}
		src, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = parser.ParseFile(token.NewFileSet(), path, src, 0); err != nil {
			t.Fatal(err)
		}
		for _, call := range []string{"os.Getenv(", "os.LookupEnv(", "os.Environ(", "os.ReadFile(", "os.Open("} {
			rest := string(src)
			for {
				at := strings.Index(rest, call)
				if at < 0 {
					break
				}
				rest = rest[at+len(call):]
				read = append(read, call+rest[:strings.IndexAny(rest, ")\n")]+")")
			}
		}
	}
	slices.Sort(read)
	want := []string{`os.Getenv("TOD_DEVICE_DENY_CIDRS")`, `os.Getenv("TOD_VPN_SITE_ROUTES")`}
	if !slices.Equal(read, want) {
		t.Fatalf("the runner reads %v, want %v", read, want)
	}
}

// perAddress fails each dial with the error set for that address.
type perAddress struct {
	*fakeNet
	errs map[string]error
}

func (d perAddress) Dial(_ context.Context, _ string, to netip.AddrPort) (net.Conn, error) {
	return nil, &net.OpError{Op: "dial", Err: d.errs[to.Addr().String()]}
}

// When a name has several addresses and they fail differently, an answer from the target
// (refused, reset, unreachable host) counts for more than this server having no route to
// one of them, in whichever order they were tried.
func TestATargetsOwnFailureOutweighsAMissingRoute(t *testing.T) {
	for _, order := range [][]string{{"203.0.113.10", "2001:db8::10"}, {"2001:db8::10", "203.0.113.10"}} {
		f := newFake()
		f.name("svc.example.net", order...)
		d := perAddress{f, map[string]error{"203.0.113.10": syscall.ECONNREFUSED, "2001:db8::10": syscall.ENETUNREACH}}
		r := Run(context.Background(), testGuard(t), Check{Kind: "tcp", Target: "svc.example.net", Port: 80, Timeout: time.Second}, d)
		if r.State != "fail" || r.Detail["reason"] != "The connection was refused." {
			t.Errorf("order %v: state %q detail %v", order, r.State, r.Detail)
		}
	}
	// With no route to any of them it is this server's trouble.
	f := newFake()
	f.name("svc.example.net", "203.0.113.10", "2001:db8::10")
	d := perAddress{f, map[string]error{"203.0.113.10": syscall.ENETUNREACH, "2001:db8::10": syscall.ENETUNREACH}}
	r := Run(context.Background(), testGuard(t), Check{Kind: "tcp", Target: "svc.example.net", Port: 80, Timeout: time.Second}, d)
	want(t, r, "error", "no route")
}

// Why the server could not run a check is stored and shown as it is, so it is one of a few
// fixed sentences: short, plain, and holding no address, name or number from the check.
func TestReasonsForNotRunningAreFixedSentences(t *testing.T) {
	port, _ := victim(t)
	g := siteGuard(t, testSites)
	unreadable := NewGuard(testDeny, testAttache).WithSiteRoutes("{")
	var none *Guard
	f := newFake()
	f.pingErr = &os.SyscallError{Syscall: "socket", Err: syscall.EACCES}
	f.resolveErr["down.example.net"] = &net.DNSError{Err: "i/o timeout", Name: "down.example.net", IsTimeout: true}
	noRoute := dialErr{f, &net.OpError{Op: "dial", Err: syscall.ENETUNREACH}}
	type run struct {
		guard *Guard
		net   Dialer
		check Check
	}
	runs := []run{
		{none, f, Check{Kind: "tcp", Target: "203.0.113.10", Port: port}},
		{unreadable, f, Check{Kind: "tcp", Target: "203.0.113.10", Port: port}},
		{unreadable, f, Check{Kind: "tcp", Target: "down.example.net", Port: port}},
		{g, noRoute, Check{Kind: "tcp", Target: "203.0.113.10", Port: port}},
		{g, dialErr{f, &net.OpError{Op: "dial", Err: syscall.EACCES}}, Check{Kind: "tcp", Target: "203.0.113.10", Port: port}},
		{g, dialErr{f, &net.OpError{Op: "dial", Err: syscall.EMFILE}}, Check{Kind: "tcp", Target: "203.0.113.10", Port: port}},
		{g, f, Check{Kind: "tcp", Target: "down.example.net", Port: port}},
		{g, f, Check{Kind: "tcp", Target: "203.0.113.10"}},
		{g, f, Check{Kind: "tcp", Target: "sv c.example.net", Port: port}},
		{g, f, Check{Kind: "tcp", Target: "localhost", Port: port}},
		{g, f, Check{Kind: "ping", Target: "203.0.113.10"}},
		{g, f, Check{Kind: "traceroute", Target: "203.0.113.10"}},
		{g, f, Check{Kind: "smtp", Target: "203.0.113.10"}},
		{g, f, Check{Kind: "certificate", Target: "203.0.113.10", Port: 70000}},
		{g, f, Check{Kind: "http", Target: "ftp://203.0.113.10/"}},
		{g, f, Check{Kind: "http", Target: "http://user:secret@203.0.113.10/"}},
		{g, f, Check{Kind: "http", Target: "http://203.0.113.10:0/"}},
		{g, f, Check{Kind: "http", Target: "http://203.0.113.10/", Options: Options{Method: "POST"}}},
		{g, f, Check{Kind: "dns", Target: "svc.example.net", Options: Options{Server: "ns.example.net"}}},
		{g, f, Check{Kind: "dns", Target: "svc.example.net", Options: Options{Server: "203.0.113.53", Record: "SRV"}}},
		{g, f, Check{Kind: "dns", Target: "bad..name", Options: Options{Server: "203.0.113.53"}}},
	}
	for _, ip := range []string{"127.0.0.1", "169.254.169.254", "224.0.0.1", "172.30.250.5", "10.10.8.2", "203.0.113.133", "240.0.0.1", "fe80::1%eth0", "64:ff9b:1::1"} {
		runs = append(runs, run{g, f, Check{Kind: "tcp", Target: ip, Port: port}})
	}
	for _, r := range runs {
		r.check.ID, r.check.TenantID, r.check.Timeout = "00000000-0000-4000-8000-0000000000c1", orgA, time.Second
		got := Run(context.Background(), r.guard, r.check, r.net)
		reason, _ := got.Detail["reason"].(string)
		if got.State != "error" && got.State != "unsupported" {
			t.Errorf("%s %q: state %q (%v), want a run that could not happen", r.check.Kind, r.check.Target, got.State, got.Detail)
			continue
		}
		plain := printable(reason, 160) == reason && !strings.ContainsAny(reason, "0123456789")
		if reason == "" || !plain || !strings.HasSuffix(reason, ".") || len(got.Detail) != 1 {
			t.Errorf("%s %q: reason %q, detail %v", r.check.Kind, r.check.Target, reason, got.Detail)
		}
		for _, secret := range []string{r.check.Target, "example.net", "secret", "eth"} {
			if strings.Contains(reason, secret) {
				t.Errorf("%s %q: the reason repeats %q: %s", r.check.Kind, r.check.Target, secret, reason)
			}
		}
	}
}

// A network listed under an id that is no organization's (a typing slip such as capitals,
// or an id that does not exist) is allotted to nobody: no organization's check reaches it.
func TestANetworkUnderAnIdThatIsNoOrganizationsIsClosedToEveryone(t *testing.T) {
	table := `{"` + strings.ToUpper(orgA) + `": ["198.51.100.0/24", "2001:db8:a::/48"], "no-such-organization": ["203.0.113.0/24"]}`
	g := NewGuard(testDeny, testAttache).WithSiteRoutes(table)
	if g.Fault() != "" {
		t.Fatalf("fault %q", g.Fault())
	}
	if err := g.AllowedFor(netip.MustParseAddr("192.0.2.10"), orgA, netip.Prefix{}); err != nil {
		t.Fatalf("an address outside the table is refused: %v", err)
	}
	for _, text := range []string{"198.51.100.7", "2001:db8:a::7", "203.0.113.7", "::ffff:198.51.100.7", "64:ff9b::203.0.113.7"} {
		ip := netip.MustParseAddr(text)
		for _, tenant := range []string{orgA, orgB, "", "00000000-0000-4000-8000-0000000000c9"} {
			err := g.AllowedFor(ip, tenant, netip.Prefix{})
			if err == nil {
				t.Errorf("%s is open to organization %q", text, tenant)
			} else if err.Error() != reasonGeneral {
				t.Errorf("%s for %q: %v", text, tenant, err)
			}
		}
	}
	// The same through a run: nothing is dialled.
	for _, tenant := range []string{orgA, orgB} {
		f := newFake()
		got := Run(context.Background(), g, Check{ID: "00000000-0000-4000-8000-0000000000c1", TenantID: tenant, Kind: "tcp", Target: "198.51.100.7", Port: 443, Timeout: time.Second}, f)
		if got.State != StateError || len(f.dials) != 0 {
			t.Errorf("organization %s: %s %v, dials %v", tenant, got.State, got.Detail, f.dials)
		}
	}
}
