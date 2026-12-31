package synthetic

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"golang.org/x/net/dns/dnsmessage"
)

// fakeNet stands where the network is. It answers name lookups from a table and carries a
// connection for a documentation address to a listener on loopback. Run still applies the
// real guard to every address before it gets here: there is no switch that turns it off.
// A dial to a real loopback address is carried out as asked, so a check that slipped past
// the guard would reach its victim and the test would see it.
type fakeNet struct {
	mu         sync.Mutex
	answers    map[string][][]netip.Addr // successive answers for a name; the last repeats
	resolveErr map[string]error
	resolves   map[string]int
	unrooted   []string // names the resolver was asked for without a final dot
	routes     map[netip.AddrPort]string
	dials      []string
	block      bool
	late       bool // with block: connect anyway, just after the caller has given up
	pingConn   net.PacketConn
	pingErr    error
	pings      []netip.Addr
	socketRead atomic.Int64
	inFlight   atomic.Int64 // dials that have not returned
}

func newFake() *fakeNet {
	return &fakeNet{answers: map[string][][]netip.Addr{}, resolveErr: map[string]error{},
		resolves: map[string]int{}, routes: map[netip.AddrPort]string{}}
}

func (f *fakeNet) name(name string, answers ...string) {
	var set []netip.Addr
	for _, a := range answers {
		set = append(set, netip.MustParseAddr(a))
	}
	f.answers[name] = append(f.answers[name], set)
}

func (f *fakeNet) Resolve(_ context.Context, name string) ([]netip.Addr, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	// The runner asks for a name with its final dot. The tables here hold it without.
	if !strings.HasSuffix(name, ".") {
		f.unrooted = append(f.unrooted, name)
	}
	name = strings.TrimSuffix(name, ".")
	n := f.resolves[name]
	f.resolves[name]++
	if err := f.resolveErr[name]; err != nil {
		return nil, err
	}
	sets := f.answers[name]
	if len(sets) == 0 {
		return nil, &net.DNSError{Err: "no such host", Name: name, IsNotFound: true}
	}
	return sets[min(n, len(sets)-1)], nil
}

var documentation = []netip.Prefix{
	netip.MustParsePrefix("192.0.2.0/24"), netip.MustParsePrefix("198.51.100.0/24"),
	netip.MustParsePrefix("203.0.113.0/24"), netip.MustParsePrefix("2001:db8::/32"),
}

func (f *fakeNet) Dial(ctx context.Context, network string, to netip.AddrPort) (net.Conn, error) {
	f.inFlight.Add(1)
	defer f.inFlight.Add(-1)
	f.mu.Lock()
	f.dials = append(f.dials, network+" "+to.String())
	target, routed := f.routes[to]
	f.mu.Unlock()
	if f.block {
		<-ctx.Done()
		if !f.late {
			return nil, ctx.Err()
		}
		time.Sleep(20 * time.Millisecond)
		ctx = context.Background()
	}
	if !routed {
		known := to.Addr().IsLoopback()
		for _, p := range documentation {
			known = known || p.Contains(to.Addr())
		}
		if !known {
			return nil, &net.OpError{Op: "dial", Err: syscall.EHOSTUNREACH}
		}
		target = net.JoinHostPort("127.0.0.1", strconv.Itoa(int(to.Port())))
	}
	conn, err := (&net.Dialer{}).DialContext(ctx, network, target)
	if err != nil {
		return nil, err
	}
	return &countedConn{Conn: conn, read: &f.socketRead}, nil
}

func (f *fakeNet) Ping(_ context.Context, to netip.Addr) (net.PacketConn, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.pings = append(f.pings, to)
	return f.pingConn, f.pingErr
}

func (f *fakeNet) dialed() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]string(nil), f.dials...)
}

// seen holds what a server goroutine saw, for the test to read.
type seen[T any] struct {
	mu sync.Mutex
	v  T
}

func (s *seen[T]) set(v T) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.v = v
}

func (s *seen[T]) get() T {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.v
}

// settled gives a listener's accept loop a moment, then reads its counter.
func settled(hits *atomic.Int64, want int64) int64 {
	for i := 0; i < 50 && hits.Load() != want; i++ {
		time.Sleep(10 * time.Millisecond)
	}
	return hits.Load()
}

// quiet gives a connection that should never arrive a moment to arrive, then reads the counter.
func quiet(hits *atomic.Int64) int64 {
	time.Sleep(30 * time.Millisecond)
	return hits.Load()
}

type countedConn struct {
	net.Conn
	read *atomic.Int64
}

func (c *countedConn) Read(p []byte) (int, error) {
	n, err := c.Conn.Read(p)
	c.read.Add(int64(n))
	return n, err
}

// run applies the invariants every result must hold, whatever the check.
func run(t *testing.T, f *fakeNet, c Check) Result {
	t.Helper()
	if c.Timeout == 0 {
		c.Timeout = 3 * time.Second
	}
	c.ID, c.TenantID = "00000000-0000-4000-8000-0000000000c1", "00000000-0000-4000-8000-0000000000a1"
	r := Run(context.Background(), testGuard(t), c, f)
	if len(f.unrooted) != 0 {
		t.Fatalf("the resolver was asked for %q, which lets it try its own search domains", f.unrooted)
	}
	switch r.State {
	case "ok", "fail", "error", "unsupported":
	default:
		t.Fatalf("state %q is not one the database accepts", r.State)
	}
	raw, err := json.Marshal(r.Detail)
	if err != nil {
		t.Fatalf("detail does not encode: %v", err)
	}
	if size := asTheAPIMeasures(t, raw); size > 3500 {
		t.Fatalf("detail is %d bytes as the API measures it, and it keeps at most 3500", size)
	}
	return r
}

// asTheAPIMeasures is the length of a detail as the API's own encoder writes it before it
// decides whether to keep it: a space after every comma and colon between values, and every
// character outside ASCII written as \uXXXX.
func asTheAPIMeasures(t *testing.T, raw []byte) int {
	t.Helper()
	var spaced bytes.Buffer
	if err := json.Indent(&spaced, raw, "", " "); err != nil {
		t.Fatal(err)
	}
	// Indented form has a newline where the API has ", " and ": " as the API has: count one
	// byte for each separator on top of the compact form.
	separators := bytes.Count(spaced.Bytes(), []byte(",\n")) + bytes.Count(spaced.Bytes(), []byte("\": "))
	size := len(raw) + separators
	for _, r := range string(raw) {
		switch {
		case r >= 0x10000:
			size += 12 - 4
		case r >= 0x800:
			size += 6 - 3
		case r >= 0x80:
			size += 6 - 2
		}
	}
	return size
}

// Whatever a run finds, its detail fits what the API keeps. Should one ever not fit, it is
// replaced by the note the API itself uses.
func TestAnOversizedDetailIsReplacedByANote(t *testing.T) {
	big := Result{State: "fail", Detail: map[string]any{"reason": strings.Repeat("é", 1000)}}
	got := bounded(big)
	if len(got.Detail) != 1 || got.Detail["note"] != "The detail could not be stored." || got.State != "fail" {
		t.Fatalf("detail %v", got.Detail)
	}
	small := Result{State: "ok", Detail: map[string]any{"address": "203.0.113.10"}}
	if got = bounded(small); len(got.Detail) != 1 || got.Detail["address"] != "203.0.113.10" {
		t.Fatalf("detail %v", got.Detail)
	}
}

func TestTextFromTheNetworkIsMadePlain(t *testing.T) {
	for in, out := range map[string]string{
		"plain text 123 ~":      "plain text 123 ~",
		"quote\" and \\ slash":  "quote? and ? slash",
		"caf\xc3\xa9":           "caf??",
		"\x1b[31mred\x00\x7f\n": "?[31mred???",
		"":                      "",
	} {
		if got := printable(in, 100); got != out {
			t.Errorf("%q became %q, want %q", in, got, out)
		}
	}
	if got := printable(strings.Repeat("a", 50), 10); got != "aaaaaaaaaa" {
		t.Errorf("not cut: %q", got)
	}
}

func want(t *testing.T, r Result, state, reasonHas string) {
	t.Helper()
	reason, _ := r.Detail["reason"].(string)
	if r.State != state || !strings.Contains(reason, reasonHas) {
		t.Fatalf("got state %q reason %q, want %q with %q (detail %v)", r.State, reason, state, reasonHas, r.Detail)
	}
}

// victim is a loopback listener that counts every connection it receives.
func victim(t *testing.T) (port int, hits *atomic.Int64) {
	t.Helper()
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	hits = &atomic.Int64{}
	t.Cleanup(func() { l.Close() })
	go func() {
		for {
			conn, err := l.Accept()
			if err != nil {
				return
			}
			hits.Add(1)
			conn.Close()
		}
	}()
	return l.Addr().(*net.TCPAddr).Port, hits
}

func portOf(t *testing.T, ts *httptest.Server) int {
	t.Helper()
	return ts.Listener.Addr().(*net.TCPAddr).Port
}

func TestTCPConnectsToTheCheckedAddress(t *testing.T) {
	port, hits := victim(t)
	f := newFake()
	f.name("svc.example.net", "203.0.113.10")
	r := run(t, f, Check{Kind: "tcp", Target: "svc.example.net", Port: port})
	want(t, r, "ok", "")
	if r.LatencyMS == nil || *r.LatencyMS < 0 {
		t.Fatalf("latency %v", r.LatencyMS)
	}
	if got := f.dialed(); len(got) != 1 || got[0] != fmt.Sprintf("tcp 203.0.113.10:%d", port) {
		t.Fatalf("dialed %v", got)
	}
	if settled(hits, 1) != 1 || r.Detail["address"] != "203.0.113.10" {
		t.Fatalf("hits %d detail %v", hits.Load(), r.Detail)
	}
}

func TestTCPClosedPortIsAFailureOfTheTarget(t *testing.T) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := l.Addr().(*net.TCPAddr).Port
	l.Close()
	f := newFake()
	want(t, run(t, f, Check{Kind: "tcp", Target: "203.0.113.10", Port: port}), "fail", "refused")
	if f.resolves["203.0.113.10"] != 0 {
		t.Fatal("a literal address was sent to the resolver")
	}
}

// The name answers with a public address when the check resolves it and with loopback to
// anyone who asks again. The connection must go to the address that was checked.
func TestRebindingBetweenResolutionAndDial(t *testing.T) {
	port, hits := victim(t)
	f := newFake()
	f.name("rebind.example.net", "203.0.113.10")
	f.name("rebind.example.net", "127.0.0.1")
	// The documentation address has no listener: only a second lookup could reach the victim.
	f.routes[netip.MustParseAddrPort(fmt.Sprintf("203.0.113.10:%d", port))] = "127.0.0.1:1"

	r := run(t, f, Check{Kind: "tcp", Target: "rebind.example.net", Port: port})
	if got := f.dialed(); len(got) != 1 || got[0] != fmt.Sprintf("tcp 203.0.113.10:%d", port) {
		t.Fatalf("dialed %v, want only the checked address", got)
	}
	if f.resolves["rebind.example.net"] != 1 {
		t.Fatalf("resolved %d times, want once", f.resolves["rebind.example.net"])
	}
	if quiet(hits) != 0 || r.State != "fail" {
		t.Fatalf("victim saw %d connections, state %q", hits.Load(), r.State)
	}

	// The next run resolves again, now gets loopback, and is refused before any socket opens.
	r = run(t, f, Check{Kind: "tcp", Target: "rebind.example.net", Port: port})
	want(t, r, "fail", "could not be checked")
	if len(f.dialed()) != 1 || quiet(hits) != 0 {
		t.Fatalf("dialed %v, victim saw %d connections", f.dialed(), hits.Load())
	}
	if _, shown := r.Detail["address"]; shown {
		t.Fatal("a refused address was reported back")
	}
}

func TestHTTPRebindingBetweenResolutionAndDial(t *testing.T) {
	hits := &atomic.Int64{}
	ts := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { hits.Add(1) }))
	defer ts.Close()
	f := newFake()
	f.name("rebind.example.net", "203.0.113.10")
	f.name("rebind.example.net", "127.0.0.1")
	f.routes[netip.MustParseAddrPort(fmt.Sprintf("203.0.113.10:%d", portOf(t, ts)))] = "127.0.0.1:1"
	url := fmt.Sprintf("http://rebind.example.net:%d/", portOf(t, ts))

	r := run(t, f, Check{Kind: "http", Target: url})
	if got := f.dialed(); len(got) != 1 || !strings.HasPrefix(got[0], "tcp 203.0.113.10:") {
		t.Fatalf("dialed %v", got)
	}
	if f.resolves["rebind.example.net"] != 1 || quiet(hits) != 0 || r.State != "fail" {
		t.Fatalf("resolves %d hits %d state %q", f.resolves["rebind.example.net"], hits.Load(), r.State)
	}
	want(t, run(t, f, Check{Kind: "http", Target: url}), "fail", "could not be checked")
	if quiet(hits) != 0 || len(f.dialed()) != 1 {
		t.Fatalf("hits %d dialed %v", hits.Load(), f.dialed())
	}
}

// One refused address among several refuses the whole check: a name that points partly
// inside is not one to connect to at all.
func TestOneRefusedAddressRefusesTheCheck(t *testing.T) {
	port, hits := victim(t)
	for _, bad := range []string{"127.0.0.1", "::ffff:127.0.0.1", "169.254.169.254", "172.30.250.5", "10.10.8.2", "64:ff9b::7f00:1"} {
		f := newFake()
		f.name("mixed.example.net", "203.0.113.10", "203.0.113.11", bad)
		r := run(t, f, Check{Kind: "tcp", Target: "mixed.example.net", Port: port})
		if r.State != "fail" || r.Detail["reason"] != reasonName || len(f.dialed()) != 0 {
			t.Fatalf("%s: state %q dialed %v", bad, r.State, f.dialed())
		}
	}
	if quiet(hits) != 0 {
		t.Fatalf("victim saw %d connections", hits.Load())
	}
}

func TestLiteralRefusedTargets(t *testing.T) {
	port, hits := victim(t)
	for _, target := range []string{"127.0.0.1", "::1", "::ffff:127.0.0.1", "169.254.169.254", "fd00:ec2::254", "172.30.250.5", "10.10.8.2"} {
		for _, kind := range []string{"tcp", "certificate", "ping"} {
			f := newFake()
			f.pingErr = errors.New("the test opens no ping socket")
			r := run(t, f, Check{Kind: kind, Target: target, Port: port})
			if r.State != "error" || len(f.dialed()) != 0 || len(f.pings) != 0 {
				t.Fatalf("%s %s: state %q dialed %v pings %v", kind, target, r.State, f.dialed(), f.pings)
			}
		}
		f := newFake()
		url := "http://" + net.JoinHostPort(target, strconv.Itoa(port)) + "/"
		if r := run(t, f, Check{Kind: "http", Target: url}); r.State != "error" || len(f.dialed()) != 0 {
			t.Fatalf("http %s: state %q dialed %v", target, r.State, f.dialed())
		}
	}
	if quiet(hits) != 0 {
		t.Fatalf("victim saw %d connections", hits.Load())
	}
}

func TestOwnTunnelIsReachableAndOthersAreNot(t *testing.T) {
	port, _ := victim(t)
	f := newFake()
	f.routes[netip.MustParseAddrPort(fmt.Sprintf("10.10.7.2:%d", port))] = fmt.Sprintf("127.0.0.1:%d", port)
	want(t, run(t, f, Check{Kind: "tcp", Target: "10.10.7.2", Port: port, Tunnel: ownTunnel}), "ok", "")
	want(t, run(t, f, Check{Kind: "tcp", Target: "10.10.7.2", Port: port}), "error", "another organization")
	want(t, run(t, f, Check{Kind: "tcp", Target: "10.10.8.2", Port: port, Tunnel: ownTunnel}), "error", "another organization")
}

func TestResolverTroubleIsNotATargetFailure(t *testing.T) {
	f := newFake()
	f.resolveErr["svc.example.net"] = &net.DNSError{Err: "i/o timeout", Name: "svc.example.net", IsTimeout: true}
	want(t, run(t, f, Check{Kind: "tcp", Target: "svc.example.net", Port: 80}), "error", "resolver")
	// A name that does not exist is the target's failure.
	want(t, run(t, f, Check{Kind: "tcp", Target: "gone.example.net", Port: 80}), "fail", "could not be checked")
	// A name with no address at all cannot be connected to.
	f.answers["empty.example.net"] = [][]netip.Addr{{}}
	want(t, run(t, f, Check{Kind: "tcp", Target: "empty.example.net", Port: 80}), "fail", "could not be checked")
}

func TestNoRouteFromHereIsNotATargetFailure(t *testing.T) {
	f := newFake()
	r := Run(context.Background(), testGuard(t), Check{Kind: "tcp", Target: "203.0.113.10", Port: 80, Timeout: time.Second},
		dialErr{f, &net.OpError{Op: "dial", Err: syscall.ENETUNREACH}})
	want(t, r, "error", "no route")
	r = Run(context.Background(), testGuard(t), Check{Kind: "tcp", Target: "203.0.113.10", Port: 80, Timeout: time.Second},
		dialErr{f, &net.OpError{Op: "dial", Err: syscall.EACCES}})
	want(t, r, "error", "not permitted")
	r = Run(context.Background(), testGuard(t), Check{Kind: "tcp", Target: "203.0.113.10", Port: 80, Timeout: time.Second},
		dialErr{f, &net.OpError{Op: "dial", Err: syscall.EHOSTUNREACH}})
	want(t, r, "fail", "unreachable")
}

type dialErr struct {
	*fakeNet
	err error
}

func (d dialErr) Dial(context.Context, string, netip.AddrPort) (net.Conn, error) { return nil, d.err }

func TestHTTPHostHeaderCarriesTheNameAndTheSocketTheCheckedAddress(t *testing.T) {
	var got seen[*http.Request]
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got.set(r.Clone(context.Background()))
		w.WriteHeader(http.StatusOK)
		fmt.Fprint(w, "status: all systems go")
	}))
	defer ts.Close()
	f := newFake()
	f.name("svc.example.net", "198.51.100.20")
	url := fmt.Sprintf("http://svc.example.net:%d/health?probe=1", portOf(t, ts))
	r := run(t, f, Check{Kind: "http", Target: url, Options: Options{Method: "GET", Status: 200, Match: "systems go"}})
	want(t, r, "ok", "")
	host, uri, agent, headers := got.get().Host, got.get().RequestURI, got.get().UserAgent(), got.get().Header
	if host != fmt.Sprintf("svc.example.net:%d", portOf(t, ts)) || uri != "/health?probe=1" {
		t.Fatalf("Host %q, request line %q", host, uri)
	}
	if got := f.dialed(); len(got) != 1 || got[0] != fmt.Sprintf("tcp 198.51.100.20:%d", portOf(t, ts)) {
		t.Fatalf("dialed %v", got)
	}
	if f.resolves["svc.example.net"] != 1 {
		t.Fatalf("resolved %d times", f.resolves["svc.example.net"])
	}
	for _, secret := range []string{"Cookie", "Authorization", "Proxy-Authorization"} {
		if headers.Get(secret) != "" {
			t.Fatalf("request carried %s", secret)
		}
	}
	if agent == "" || r.Detail["status"] != 200 || r.Detail["match"] != true {
		t.Fatalf("agent %q detail %v", agent, r.Detail)
	}
	raw, _ := json.Marshal(r.Detail)
	if strings.Contains(string(raw), "systems") {
		t.Fatalf("the body reached the detail: %s", raw)
	}
	if r.LatencyMS == nil || r.Detail["address"] != "198.51.100.20" {
		t.Fatalf("latency %v detail %v", r.LatencyMS, r.Detail)
	}
}

func TestHTTPStatusAndMatchDecideTheState(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/down" {
			w.WriteHeader(http.StatusServiceUnavailable)
		}
		if r.Method != http.MethodHead {
			fmt.Fprint(w, "hello")
		}
	}))
	defer ts.Close()
	f := newFake()
	base := fmt.Sprintf("http://203.0.113.10:%d", portOf(t, ts))
	want(t, run(t, f, Check{Kind: "http", Target: base + "/"}), "ok", "")
	want(t, run(t, f, Check{Kind: "http", Target: base + "/", Options: Options{Method: "HEAD"}}), "ok", "")
	want(t, run(t, f, Check{Kind: "http", Target: base + "/down"}), "fail", "503")
	want(t, run(t, f, Check{Kind: "http", Target: base + "/down", Options: Options{Status: 503}}), "ok", "")
	want(t, run(t, f, Check{Kind: "http", Target: base + "/", Options: Options{Status: 204}}), "fail", "200")
	r := run(t, f, Check{Kind: "http", Target: base + "/", Options: Options{Match: "goodbye"}})
	want(t, r, "fail", "text")
	if r.Detail["match"] != false {
		t.Fatalf("detail %v", r.Detail)
	}
	want(t, run(t, f, Check{Kind: "http", Target: base + "/", Options: Options{Method: "POST"}}), "error", "GET or HEAD")
	want(t, run(t, f, Check{Kind: "http", Target: "ftp://203.0.113.10/"}), "error", "http")
	want(t, run(t, f, Check{Kind: "http", Target: "http://user:secret@203.0.113.10/"}), "error", "user name")
}

func TestHTTPSServerNameCarriesTheName(t *testing.T) {
	var sni atomic.Value
	ts := httptest.NewUnstartedServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {}))
	ts.TLS = &tls.Config{GetConfigForClient: func(hello *tls.ClientHelloInfo) (*tls.Config, error) {
		sni.Store(hello.ServerName)
		return nil, nil
	}}
	ts.StartTLS()
	defer ts.Close()
	f := newFake()
	f.name("secure.example.net", "198.51.100.21")
	url := fmt.Sprintf("https://secure.example.net:%d/", portOf(t, ts))
	r := run(t, f, Check{Kind: "http", Target: url})
	// The test server's certificate is signed by nobody the system trusts: the target fails.
	want(t, r, "fail", "certificate")
	if sni.Load() != "secure.example.net" {
		t.Fatalf("server name %v", sni.Load())
	}
	if got := f.dialed(); len(got) != 1 || got[0] != fmt.Sprintf("tcp 198.51.100.21:%d", portOf(t, ts)) {
		t.Fatalf("dialed %v", got)
	}
}

// The standard library reads the proxy variables once for the whole process, so this test
// runs its body in a process of its own, where nothing has read them before it sets them.
func TestHTTPIgnoresEnvironmentProxies(t *testing.T) {
	if os.Getenv("TOD_CHECK_PROXY_TEST") == "" {
		child := exec.Command(os.Args[0], "-test.run=^TestHTTPIgnoresEnvironmentProxies$", "-test.count=1")
		child.Env = append(os.Environ(), "TOD_CHECK_PROXY_TEST=1")
		if out, err := child.CombinedOutput(); err != nil {
			t.Fatalf("%v\n%s", err, out)
		}
		return
	}
	proxyPort, proxyHits := victim(t)
	proxy := fmt.Sprintf("http://127.0.0.1:%d", proxyPort)
	for _, key := range []string{"HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"} {
		t.Setenv(key, proxy)
	}
	t.Setenv("NO_PROXY", "")
	t.Setenv("no_proxy", "")
	var got seen[*http.Request]
	ts := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
		got.set(r.Clone(context.Background()))
	}))
	defer ts.Close()
	f := newFake()
	f.name("svc.example.net", "203.0.113.10")
	want(t, run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://svc.example.net:%d/direct", portOf(t, ts))}), "ok", "")
	// A request sent by way of a proxy names the whole URL on its request line.
	uri := got.get().RequestURI
	proxyHeader := got.get().Header.Get("Proxy-Connection") != "" || got.get().Header.Get("Proxy-Authorization") != ""
	if uri != "/direct" || proxyHeader || quiet(proxyHits) != 0 {
		t.Fatalf("request line %q, proxy header %v, proxy connections %d", uri, proxyHeader, proxyHits.Load())
	}
	for _, d := range f.dialed() {
		if strings.Contains(d, strconv.Itoa(proxyPort)) {
			t.Fatalf("dialed the proxy: %v", f.dialed())
		}
	}
}

func redirector(t *testing.T, to func(r *http.Request) string) (*httptest.Server, *atomic.Int64) {
	t.Helper()
	hits := &atomic.Int64{}
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		if next := to(r); next != "" {
			http.SetCookie(w, &http.Cookie{Name: "session", Value: "kept"})
			w.Header().Set("Location", next)
			w.WriteHeader(http.StatusFound)
			return
		}
		fmt.Fprint(w, "arrived")
	}))
	t.Cleanup(ts.Close)
	return ts, hits
}

func TestRedirectToMetadataIsRefused(t *testing.T) {
	for _, location := range []string{
		"http://169.254.169.254/latest/meta-data/",
		"http://[fd00:ec2::254]/latest/",
		"http://[::ffff:169.254.169.254]/latest/",
		"http://[::ffff:127.0.0.1]:PORT/",
		"http://127.0.0.1:PORT/",
		"http://meta.example.net/", // a name that resolves to the metadata address
		"http://172.30.250.5:8200/v1/sys/health",
	} {
		port, hits := victim(t)
		location = strings.ReplaceAll(location, "PORT", strconv.Itoa(port))
		ts, served := redirector(t, func(*http.Request) string { return location })
		f := newFake()
		f.name("meta.example.net", "169.254.169.254")
		r := run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts))})
		// A refused address says so. A refused name reads like any name that leads nowhere.
		state := "error"
		if strings.Contains(location, "meta.example.net") {
			state = "fail"
		}
		if r.State != state || len(f.dialed()) != 1 || served.Load() != 1 || quiet(hits) != 0 {
			t.Fatalf("%s: state %q detail %v dialed %v victim %d", location, r.State, r.Detail, f.dialed(), hits.Load())
		}
		if r.Detail["redirects"] != 1 {
			t.Fatalf("%s: detail %v", location, r.Detail)
		}
	}
}

func TestRedirectToAnotherHostIsResolvedAndCheckedAgain(t *testing.T) {
	var got seen[*http.Request]
	second := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got.set(r.Clone(context.Background()))
		fmt.Fprint(w, "arrived")
	}))
	defer second.Close()
	first, _ := redirector(t, func(*http.Request) string {
		return fmt.Sprintf("http://b.example.net:%d/landing", portOf(t, second))
	})
	f := newFake()
	f.name("a.example.net", "203.0.113.10")
	f.name("b.example.net", "198.51.100.30")
	r := run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://a.example.net:%d/", portOf(t, first)), Options: Options{Match: "arrived"}})
	want(t, r, "ok", "")
	wantDials := []string{
		fmt.Sprintf("tcp 203.0.113.10:%d", portOf(t, first)),
		fmt.Sprintf("tcp 198.51.100.30:%d", portOf(t, second)),
	}
	if got := f.dialed(); len(got) != 2 || got[0] != wantDials[0] || got[1] != wantDials[1] {
		t.Fatalf("dialed %v, want %v", got, wantDials)
	}
	if f.resolves["a.example.net"] != 1 || f.resolves["b.example.net"] != 1 {
		t.Fatalf("resolves %v", f.resolves)
	}
	secondHost, cookie := got.get().Host, got.get().Header.Get("Cookie")
	if secondHost != fmt.Sprintf("b.example.net:%d", portOf(t, second)) || cookie != "" {
		t.Fatalf("second Host %q cookie %q", secondHost, cookie)
	}
	if r.Detail["redirects"] != 1 || r.Detail["address"] != "198.51.100.30" {
		t.Fatalf("detail %v", r.Detail)
	}
}

func TestRedirectSameHostKeepsNoCookie(t *testing.T) {
	var sent seen[[]string]
	ts, _ := redirector(t, func(r *http.Request) string {
		sent.set(append(sent.get(), r.Header.Get("Cookie")))
		if r.URL.Path == "/" {
			return "/next"
		}
		return ""
	})
	f := newFake()
	want(t, run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts))}), "ok", "")
	if cookies := sent.get(); len(cookies) != 2 || cookies[1] != "" {
		t.Fatalf("cookies sent: %q", cookies)
	}
}

func TestRedirectChains(t *testing.T) {
	chain := func(length int) (Result, int64) {
		ts, hits := redirector(t, func(r *http.Request) string {
			n, _ := strconv.Atoi(strings.TrimPrefix(r.URL.Path, "/"))
			if n < length {
				return fmt.Sprintf("/%d", n+1)
			}
			return ""
		})
		f := newFake()
		return run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/0", portOf(t, ts))}), hits.Load()
	}
	r, hits := chain(3)
	want(t, r, "ok", "")
	if hits != 4 || r.Detail["redirects"] != 3 {
		t.Fatalf("three redirects: %d requests, detail %v", hits, r.Detail)
	}
	// The fourth redirect is not followed: its target is never requested.
	r, hits = chain(4)
	want(t, r, "fail", "more than 3 redirects")
	if hits != 4 {
		t.Fatalf("four redirects: %d requests, want 4", hits)
	}
}

func TestRedirectsThatCannotBeFollowed(t *testing.T) {
	for location, reason := range map[string]string{
		"ftp://203.0.113.10/file":           "http",
		"file:///etc/passwd":                "http",
		"http://user:secret@203.0.113.10/":  "user name",
		"http://203.0.113.10:99999/":        "address",
		"//[::1%25lo0]/":                    "",
		"http://[::1/":                      "address",
		"http://gone.example.net/":          "could not be checked",
		"gopher://203.0.113.10:70/_payload": "http",
	} {
		ts, _ := redirector(t, func(*http.Request) string { return location })
		f := newFake()
		r := run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts))})
		got, _ := r.Detail["reason"].(string)
		if r.State == "ok" || len(f.dialed()) != 1 || !strings.Contains(got, reason) {
			t.Errorf("%q: state %q reason %q dialed %v", location, r.State, got, f.dialed())
		}
	}
}

func TestHTTPReadsAtMost64KB(t *testing.T) {
	const marker = "needle-after-the-limit"
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/plain")
		block := []byte(strings.Repeat("x", 1024))
		for i := 0; i < 64; i++ {
			if _, err := w.Write(block); err != nil {
				return
			}
		}
		fmt.Fprint(w, marker)
		for i := 0; i < 4096; i++ { // four more megabytes nobody should read
			if _, err := w.Write(block); err != nil {
				return
			}
		}
	}))
	defer ts.Close()
	f := newFake()
	r := run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts)), Options: Options{Match: marker}})
	want(t, r, "fail", "text")
	if r.Detail["bytes"] != 64<<10 || r.Detail["match"] != false {
		t.Fatalf("detail %v", r.Detail)
	}
	// Headers, chunk framing and one read buffer may sit on top of the 64 KB of body.
	if got := f.socketRead.Load(); got > 64<<10+16<<10 {
		t.Fatalf("read %d bytes from the socket", got)
	}
	// Text that ends inside the limit is found.
	r = run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts)), Options: Options{Match: "xxxx"}})
	want(t, r, "ok", "")
}

func TestTimeoutCancelsTheRun(t *testing.T) {
	stall := make(chan struct{})
	ts := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { <-stall }))
	defer ts.Close()
	defer close(stall)
	cases := map[string]Check{
		"tcp connect":   {Kind: "tcp", Target: "203.0.113.10", Port: 80},
		"http connect":  {Kind: "http", Target: "http://203.0.113.10/"},
		"certificate":   {Kind: "certificate", Target: "203.0.113.10", Port: 443},
		"dns":           {Kind: "dns", Target: "svc.example.net", Options: Options{Server: "203.0.113.53", Record: "A"}},
		"http response": {Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts))},
	}
	for name, c := range cases {
		f := newFake()
		f.block = name != "http response"
		c.Timeout = 300 * time.Millisecond
		start := time.Now()
		r := run(t, f, c)
		if took := time.Since(start); took > 2*time.Second {
			t.Fatalf("%s: took %v with a 300 ms timeout", name, took)
		}
		want(t, r, "fail", "timed out")
		// The timeout ends the attempt itself, not only the wait for it: no dial is left
		// running, holding a socket, after the result is in.
		for i := 0; i < 100 && f.inFlight.Load() != 0; i++ {
			time.Sleep(10 * time.Millisecond)
		}
		if n := f.inFlight.Load(); n != 0 {
			t.Fatalf("%s: %d connection attempts still running after the timeout", name, n)
		}
	}
	// A run whose caller has gone away stops at once and blames nobody.
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	f := newFake()
	f.block = true
	start := time.Now()
	r := Run(ctx, testGuard(t), Check{Kind: "tcp", Target: "203.0.113.10", Port: 80, Timeout: 5 * time.Second}, f)
	if r.State != "error" || time.Since(start) > time.Second {
		t.Fatalf("state %q after %v", r.State, time.Since(start))
	}
}

// A connection that completes just after the timeout must not touch a result that has
// already been returned. Run with the race detector, this fails if it does.
func TestHTTPConnectionThatArrivesAfterTheTimeout(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {}))
	defer ts.Close()
	f := newFake()
	f.block, f.late = true, true
	r := run(t, f, Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts)), Timeout: 100 * time.Millisecond})
	want(t, r, "fail", "timed out")
	time.Sleep(100 * time.Millisecond) // the late connection lands now
	if _, err := json.Marshal(r.Detail); err != nil {
		t.Fatal(err)
	}
	if _, late := r.Detail["connect_ms"]; late {
		t.Fatalf("detail changed after the result was returned: %v", r.Detail)
	}
}

// --- certificates ---

type testCA struct {
	cert *x509.Certificate
	key  *ecdsa.PrivateKey
	pool *x509.CertPool
}

func newCA(t *testing.T) testCA {
	t.Helper()
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "Test Authority"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(10 * 365 * 24 * time.Hour),
		IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := x509.ParseCertificate(der)
	pool := x509.NewCertPool()
	pool.AddCert(cert)
	return testCA{cert, key, pool}
}

func (ca testCA) leaf(t *testing.T, notAfter time.Time, names ...string) (*x509.Certificate, tls.Certificate) {
	t.Helper()
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(2), Subject: pkix.Name{CommonName: names[0]},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: notAfter, DNSNames: names,
		KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, ca.cert, &key.PublicKey, ca.key)
	if err != nil {
		t.Fatal(err)
	}
	cert, _ := x509.ParseCertificate(der)
	return cert, tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key}
}

func tlsListener(t *testing.T, cert tls.Certificate) (int, *atomic.Value) {
	t.Helper()
	sni := &atomic.Value{}
	l, err := tls.Listen("tcp", "127.0.0.1:0", &tls.Config{Certificates: []tls.Certificate{cert},
		GetConfigForClient: func(hello *tls.ClientHelloInfo) (*tls.Config, error) {
			sni.Store(hello.ServerName)
			return nil, nil
		}})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { l.Close() })
	go func() {
		for {
			conn, err := l.Accept()
			if err != nil {
				return
			}
			go func() {
				defer conn.Close()
				_ = conn.(*tls.Conn).Handshake()
				_, _ = conn.Read(make([]byte, 1))
			}()
		}
	}()
	return l.Addr().(*net.TCPAddr).Port, sni
}

func TestCertificateWithABadChainIsAFailNotAnError(t *testing.T) {
	ca := newCA(t)
	notAfter := time.Now().Add(90 * 24 * time.Hour)
	_, pair := ca.leaf(t, notAfter, "secure.example.net", "www.example.net")
	port, sni := tlsListener(t, pair)
	f := newFake()
	f.name("secure.example.net", "198.51.100.40")
	r := run(t, f, Check{Kind: "certificate", Target: "secure.example.net", Port: port, Options: Options{WarnDays: 14}})
	// Nobody the system trusts signed it. That is a finding about the target, never "error".
	// Which words the system's verifier uses differs by platform; TestCertificateVerdicts
	// pins them with a verifier that does not.
	want(t, r, "fail", "certificate")
	if r.Detail["chain"] == "ok" || r.Detail["chain"] == nil || r.Detail["issuer"] != "Test Authority" {
		t.Fatalf("detail %v", r.Detail)
	}
	if names, _ := r.Detail["names"].([]string); len(names) != 2 || names[0] != "secure.example.net" {
		t.Fatalf("names %v", r.Detail["names"])
	}
	if r.Detail["not_after"] != notAfter.UTC().Truncate(time.Second).Format(time.RFC3339) || r.LatencyMS == nil {
		t.Fatalf("detail %v latency %v", r.Detail, r.LatencyMS)
	}
	if sni.Load() != "secure.example.net" {
		t.Fatalf("server name %v", sni.Load())
	}
	if got := f.dialed(); len(got) != 1 || got[0] != fmt.Sprintf("tcp 198.51.100.40:%d", port) {
		t.Fatalf("dialed %v", got)
	}
	raw, _ := json.Marshal(r.Detail)
	if strings.Contains(string(raw), "BEGIN") || len(raw) > 1024 {
		t.Fatalf("detail carries too much: %s", raw)
	}
}

func TestCertificateNotTLSIsAFail(t *testing.T) {
	port, _ := victim(t) // accepts and closes without a handshake
	f := newFake()
	want(t, run(t, f, Check{Kind: "certificate", Target: "203.0.113.10", Port: port}), "fail", "TLS")
}

func TestCertificateVerdicts(t *testing.T) {
	ca, other := newCA(t), newCA(t)
	now := time.Now()
	// An hour over, so that whole days are left whatever second the test runs in.
	in := func(days int) time.Time { return now.Add(time.Duration(days)*24*time.Hour + time.Hour) }
	good, _ := ca.leaf(t, in(60), "secure.example.net")
	soon, _ := ca.leaf(t, in(10), "secure.example.net")
	past, _ := ca.leaf(t, now.Add(-time.Minute), "secure.example.net")
	cases := []struct {
		name   string
		leaf   *x509.Certificate
		host   string
		warn   int
		roots  *x509.CertPool
		state  string
		chain  string
		reason string
	}{
		{"trusted and far from expiry", good, "secure.example.net", 14, ca.pool, "ok", "ok", ""},
		{"expires inside the warning", soon, "secure.example.net", 14, ca.pool, "fail", "ok", "expires in 10 days"},
		{"same certificate, shorter warning", soon, "secure.example.net", 7, ca.pool, "ok", "ok", ""},
		{"expired", past, "secure.example.net", 14, ca.pool, "fail", "expired", "expired"},
		{"another name", good, "other.example.net", 14, ca.pool, "fail", "name mismatch", "not issued for"},
		{"another authority", good, "secure.example.net", 14, other.pool, "fail", "untrusted", "not trusted"},
	}
	for _, c := range cases {
		r := certResult([]*x509.Certificate{c.leaf}, c.host, c.warn, now, c.roots)
		reason, _ := r.Detail["reason"].(string)
		if r.State != c.state || r.Detail["chain"] != c.chain || !strings.Contains(reason, c.reason) {
			t.Errorf("%s: state %q chain %v reason %q", c.name, r.State, r.Detail["chain"], reason)
		}
	}
	if r := certResult(nil, "secure.example.net", 14, now, ca.pool); r.State != "fail" {
		t.Errorf("no certificate: state %q", r.State)
	}
}

func TestCertificateDetailStaysSmall(t *testing.T) {
	ca := newCA(t)
	var names []string
	for i := 0; i < 400; i++ {
		names = append(names, fmt.Sprintf("host-%03d-%s.example.net", i, strings.Repeat("a", 40)))
	}
	leaf, _ := ca.leaf(t, time.Now().Add(60*24*time.Hour), names...)
	r := certResult([]*x509.Certificate{leaf}, names[0], 14, time.Now(), ca.pool)
	raw, _ := json.Marshal(r.Detail)
	if r.State != "ok" || len(raw) >= 4096 || r.Detail["names_total"] != 400 {
		t.Fatalf("state %q, %d bytes, detail %v", r.State, len(raw), r.Detail)
	}
}

// --- ping and traceroute ---

// echoConn answers echo requests like a host would, except for the sequence numbers in drop.
type echoConn struct {
	mu       sync.Mutex
	from     net.Addr
	drop     map[int]bool
	replies  chan []byte
	sent     int
	deadline time.Time
	closed   atomic.Bool
}

func (e *echoConn) WriteTo(p []byte, to net.Addr) (int, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.sent++
	e.from = to
	seq := int(binary.BigEndian.Uint16(p[6:8]))
	if !e.drop[seq] {
		reply := append([]byte(nil), p...)
		if reply[0] == 8 {
			reply[0] = 0 // IPv4 echo reply
		} else {
			reply[0] = 129 // IPv6 echo reply
		}
		e.replies <- reply
	}
	return len(p), nil
}

func (e *echoConn) ReadFrom(p []byte) (int, net.Addr, error) {
	e.mu.Lock()
	wait := time.Until(e.deadline)
	e.mu.Unlock()
	select {
	case reply := <-e.replies:
		return copy(p, reply), e.from, nil
	case <-time.After(wait):
		return 0, nil, os.ErrDeadlineExceeded
	}
}

func (e *echoConn) Close() error                     { e.closed.Store(true); return nil }
func (e *echoConn) LocalAddr() net.Addr              { return &net.UDPAddr{} }
func (e *echoConn) SetDeadline(t time.Time) error    { return e.SetReadDeadline(t) }
func (e *echoConn) SetWriteDeadline(time.Time) error { return nil }
func (e *echoConn) SetReadDeadline(t time.Time) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.deadline = t
	return nil
}

func TestPingWithoutTheSocketIsUnsupported(t *testing.T) {
	f := newFake()
	f.name("svc.example.net", "203.0.113.10")
	f.pingErr = &os.SyscallError{Syscall: "socket", Err: syscall.EACCES}
	r := run(t, f, Check{Kind: "ping", Target: "svc.example.net"})
	want(t, r, "unsupported", "ping")
	if r.LossPct != nil || r.LatencyMS != nil {
		t.Fatalf("an unsupported ping reported loss %v latency %v", r.LossPct, r.LatencyMS)
	}
	if len(f.pings) != 1 || f.pings[0] != netip.MustParseAddr("203.0.113.10") {
		t.Fatalf("asked for a socket to %v", f.pings)
	}
}

func TestPingCountsFivePackets(t *testing.T) {
	for _, c := range []struct {
		target string
		drop   []int
		state  string
		loss   float64
	}{
		{"203.0.113.10", nil, "ok", 0},
		{"2001:db8::10", nil, "ok", 0},
		{"203.0.113.10", []int{1, 3}, "ok", 40},
		{"203.0.113.10", []int{0, 1, 2, 3, 4}, "fail", 100},
	} {
		conn := &echoConn{drop: map[int]bool{}, replies: make(chan []byte, 8)}
		for _, seq := range c.drop {
			conn.drop[seq] = true
		}
		f := newFake()
		f.pingConn = conn
		r := run(t, f, Check{Kind: "ping", Target: c.target, Timeout: time.Second})
		if r.State != c.state || r.LossPct == nil || *r.LossPct != c.loss || conn.sent != 5 || !conn.closed.Load() {
			t.Fatalf("%s drop %v: state %q loss %v sent %d closed %v detail %v", c.target, c.drop, r.State, r.LossPct, conn.sent, conn.closed.Load(), r.Detail)
		}
		if (r.LatencyMS == nil) != (c.loss == 100) {
			t.Fatalf("drop %v: latency %v", c.drop, r.LatencyMS)
		}
		// A ping that failed says how many packets went out and came back.
		if c.state == "fail" && (r.Detail["sent"] != 5 || r.Detail["received"] != 0) {
			t.Fatalf("detail %v", r.Detail)
		}
	}
}

func TestPingIgnoresRepliesThatAreNotItsOwn(t *testing.T) {
	conn := &echoConn{drop: map[int]bool{0: true, 1: true, 2: true, 3: true, 4: true}, replies: make(chan []byte, 8)}
	// All of these come from the address being checked, so only their content tells them apart.
	conn.from = &net.UDPAddr{IP: net.ParseIP("203.0.113.10")}
	// Somebody else's reply, an echo request, a short packet and a wrong sequence number.
	conn.replies <- []byte{0, 0, 0, 0, 0, 0, 0, 0, 'n', 'o', 't', 'm', 'i', 'n', 'e', '!'}
	conn.replies <- []byte{8, 0, 0, 0, 0, 0, 0, 1}
	conn.replies <- []byte{0}
	conn.replies <- []byte{0, 0, 0, 0, 0, 0, 0, 99, 1, 2, 3, 4, 5, 6, 7, 8}
	f := newFake()
	f.pingConn = conn
	r := run(t, f, Check{Kind: "ping", Target: "203.0.113.10", Timeout: time.Second})
	if r.State != "fail" || *r.LossPct != 100 {
		t.Fatalf("state %q loss %v", r.State, *r.LossPct)
	}
}

func TestTracerouteIsUnsupported(t *testing.T) {
	f := newFake()
	r := run(t, f, Check{Kind: "traceroute", Target: "203.0.113.10"})
	want(t, r, "unsupported", "raw socket")
	if len(f.dialed()) != 0 || len(f.pings) != 0 {
		t.Fatal("traceroute opened a socket")
	}
	want(t, run(t, f, Check{Kind: "smtp", Target: "203.0.113.10"}), "unsupported", "")
}

// --- DNS ---

// dnsServer answers each UDP query with what reply returns for it.
func dnsServer(t *testing.T, reply func(query []byte) []byte) string {
	t.Helper()
	pc, err := net.ListenPacket("udp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { pc.Close() })
	go func() {
		buf := make([]byte, 1500)
		for {
			n, from, err := pc.ReadFrom(buf)
			if err != nil {
				return
			}
			if out := reply(append([]byte(nil), buf[:n]...)); out != nil {
				_, _ = pc.WriteTo(out, from)
			}
		}
	}()
	return pc.LocalAddr().String()
}

// dnsReply builds a response by hand: the query's header and question, then the records.
// Each record's name is a pointer to the question name.
func dnsReply(query []byte, flags uint16, records ...[]byte) []byte {
	out := append([]byte(nil), query...)
	binary.BigEndian.PutUint16(out[2:], 0x8000|flags)
	binary.BigEndian.PutUint16(out[6:], uint16(len(records)))
	for _, r := range records {
		out = append(out, r...)
	}
	return out
}

func record(kind uint16, data []byte) []byte {
	out := []byte{0xc0, 12, byte(kind >> 8), byte(kind), 0, 1, 0, 0, 0, 60, byte(len(data) >> 8), byte(len(data))}
	return append(out, data...)
}

func dnsCheck(t *testing.T, f *fakeNet, server, name, kind string) Result {
	t.Helper()
	f.routes[netip.MustParseAddrPort("198.51.100.53:53")] = server
	return run(t, f, Check{Kind: "dns", Target: name, Options: Options{Server: "198.51.100.53", Record: kind}})
}

func TestDNSAsksTheNamedServer(t *testing.T) {
	var question seen[[]byte]
	server := dnsServer(t, func(q []byte) []byte {
		question.set(q)
		return dnsReply(q, 0, record(1, []byte{203, 0, 113, 7}), record(1, []byte{203, 0, 113, 8}))
	})
	f := newFake()
	r := dnsCheck(t, f, server, "svc.example.net", "A")
	want(t, r, "ok", "")
	if got := f.dialed(); len(got) != 1 || got[0] != "udp 198.51.100.53:53" {
		t.Fatalf("dialed %v", got)
	}
	if len(f.resolves) != 0 {
		t.Fatalf("the system resolver was asked: %v", f.resolves)
	}
	answers, _ := r.Detail["answers"].([]string)
	if r.Detail["rcode"] != "NOERROR" || len(answers) != 2 || answers[0] != "A 203.0.113.7" || r.LatencyMS == nil {
		t.Fatalf("detail %v", r.Detail)
	}
	// The question on the wire: recursion desired, one question, the name, type A, class IN.
	asked := question.get()
	wantQ := "\x03svc\x07example\x03net\x00\x00\x01\x00\x01"
	if len(asked) != 12+len(wantQ) || string(asked[12:]) != wantQ || asked[2] != 1 || asked[5] != 1 {
		t.Fatalf("query % x", asked)
	}
}

func TestDNSRecordTypes(t *testing.T) {
	name := []byte("\x04mail\xc0\x0c") // mail.<question name>
	cases := []struct {
		kind  string
		code  uint16
		data  []byte
		shown string
	}{
		{"AAAA", 28, netip.MustParseAddr("2001:db8::7").AsSlice(), "AAAA 2001:db8::7"},
		{"CNAME", 5, name, "CNAME mail.svc.example.net"},
		{"NS", 2, name, "NS mail.svc.example.net"},
		{"PTR", 12, name, "PTR mail.svc.example.net"},
		{"MX", 15, append([]byte{0, 10}, name...), "MX 10 mail.svc.example.net"},
		{"TXT", 16, []byte("\x05hello\x05world"), `TXT "hello" "world"`},
		{"SOA", 6, append(append(append([]byte{}, name...), name...), 0, 0, 0, 9, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1), "SOA mail.svc.example.net mail.svc.example.net 9"},
	}
	for _, c := range cases {
		var asked seen[uint16]
		server := dnsServer(t, func(q []byte) []byte {
			asked.set(binary.BigEndian.Uint16(q[len(q)-4:]))
			return dnsReply(q, 0, record(c.code, c.data))
		})
		r := dnsCheck(t, newFake(), server, "svc.example.net", c.kind)
		answers, _ := r.Detail["answers"].([]string)
		if qtype := asked.get(); r.State != "ok" || qtype != c.code || len(answers) != 1 || answers[0] != c.shown {
			t.Errorf("%s: state %q asked type %d answers %q detail %v", c.kind, r.State, asked.get(), answers, r.Detail)
		}
	}
	// PTR for an address asks for its reverse name.
	var reverse seen[string]
	server := dnsServer(t, func(q []byte) []byte {
		reverse.set(string(q[12:]))
		return dnsReply(q, 0, record(12, name))
	})
	dnsCheck(t, newFake(), server, "203.0.113.7", "PTR")
	if asked := reverse.get(); !strings.HasPrefix(asked, "\x017\x03113\x010\x03203\x07in-addr\x04arpa\x00") {
		t.Fatalf("PTR question %q", asked)
	}
}

func TestDNSFailuresOfTheTarget(t *testing.T) {
	f := newFake()
	nx := dnsServer(t, func(q []byte) []byte { return dnsReply(q, 3) })
	r := dnsCheck(t, f, nx, "gone.example.net", "A")
	want(t, r, "fail", "NXDOMAIN")
	if r.Detail["rcode"] != "NXDOMAIN" {
		t.Fatalf("detail %v", r.Detail)
	}
	refused := dnsServer(t, func(q []byte) []byte { return dnsReply(q, 5) })
	want(t, dnsCheck(t, f, refused, "svc.example.net", "A"), "fail", "REFUSED")
	// An answer of another type is not an answer to the question.
	empty := dnsServer(t, func(q []byte) []byte { return dnsReply(q, 0, record(5, []byte("\x04mail\xc0\x0c"))) })
	want(t, dnsCheck(t, f, empty, "svc.example.net", "AAAA"), "fail", "no AAAA record")
	silent := dnsServer(t, func([]byte) []byte { return nil })
	f.routes[netip.MustParseAddrPort("198.51.100.53:53")] = silent
	r = run(t, f, Check{Kind: "dns", Target: "svc.example.net", Timeout: 300 * time.Millisecond, Options: Options{Server: "198.51.100.53", Record: "A"}})
	want(t, r, "fail", "timed out")
	// A reply to another question, or garbage, is not accepted as the answer.
	// A reply with the right id that answers another question is not the answer either:
	// another name, another type, another class, no question, or two.
	for what, change := range map[string]func(q, reply []byte) []byte{
		"another name":  func(q, reply []byte) []byte { reply[13] ^= 0x01; return reply }, // svc -> rvc
		"another type":  func(q, reply []byte) []byte { reply[len(q)-3] = 28; return reply },
		"another class": func(q, reply []byte) []byte { reply[len(q)-1] = 3; return reply },
		"no question": func(q, reply []byte) []byte {
			out := append(append([]byte(nil), reply[:12]...), reply[len(q):]...)
			out[5] = 0
			copy(out[12:14], []byte{0, 0}) // the record's name pointer now has nothing to point at: root
			return append(out[:12], append([]byte{0}, out[14:]...)...)
		},
		"two questions": func(q, reply []byte) []byte {
			out := append(append(append([]byte(nil), reply[:len(q)]...), q[12:]...), reply[len(q):]...)
			out[5] = 2
			return out
		},
	} {
		other := dnsServer(t, func(q []byte) []byte {
			return change(q, dnsReply(q, 0, record(1, []byte{203, 0, 113, 7})))
		})
		f.routes[netip.MustParseAddrPort("198.51.100.53:53")] = other
		r = run(t, f, Check{Kind: "dns", Target: "svc.example.net", Timeout: 300 * time.Millisecond, Options: Options{Server: "198.51.100.53", Record: "A"}})
		if r.State != "fail" || r.Detail["answers"] != nil {
			t.Errorf("a reply to %s was taken as the answer: state %q detail %v", what, r.State, r.Detail)
		}
	}
	// The name is compared without regard to case, as names are.
	shouting := dnsServer(t, func(q []byte) []byte {
		reply := dnsReply(q, 0, record(1, []byte{203, 0, 113, 7}))
		copy(reply[13:16], "SVC")
		return reply
	})
	f.routes[netip.MustParseAddrPort("198.51.100.53:53")] = shouting
	want(t, run(t, f, Check{Kind: "dns", Target: "svc.example.net", Options: Options{Server: "198.51.100.53", Record: "A"}}), "ok", "")
	forged := dnsServer(t, func(q []byte) []byte {
		out := dnsReply(q, 0, record(1, []byte{203, 0, 113, 7}))
		out[0] ^= 0xff
		return out
	})
	f.routes[netip.MustParseAddrPort("198.51.100.53:53")] = forged
	r = run(t, f, Check{Kind: "dns", Target: "svc.example.net", Timeout: 300 * time.Millisecond, Options: Options{Server: "198.51.100.53", Record: "A"}})
	want(t, r, "fail", "timed out")
	garbage := dnsServer(t, func(q []byte) []byte { return append(q[:2:2], 0x80, 0, 0, 1, 0, 9, 0xff, 0xff) })
	want(t, dnsCheck(t, f, garbage, "svc.example.net", "A"), "fail", "malformed")
}

func TestDNSServerIsCheckedByTheGuard(t *testing.T) {
	hits := &atomic.Int64{}
	server := dnsServer(t, func(q []byte) []byte { hits.Add(1); return dnsReply(q, 0) })
	_, port, _ := net.SplitHostPort(server)
	for _, bad := range []string{"127.0.0.1", "::ffff:127.0.0.1", "169.254.169.254", "172.30.250.5", "10.10.8.2", "ns.example.net", ""} {
		f := newFake()
		f.name("ns.example.net", "203.0.113.53")
		// If the guard let it through, the fake would deliver the query to the listener.
		for _, ip := range []string{"127.0.0.1", "169.254.169.254", "172.30.250.5", "10.10.8.2"} {
			f.routes[netip.MustParseAddrPort(ip+":53")] = "127.0.0.1:" + port
		}
		r := run(t, f, Check{Kind: "dns", Target: "svc.example.net", Options: Options{Server: bad, Record: "A"}})
		if r.State != "error" || len(f.dialed()) != 0 || len(f.resolves) != 0 {
			t.Fatalf("server %q: state %q dialed %v resolves %v", bad, r.State, f.dialed(), f.resolves)
		}
	}
	if quiet(hits) != 0 {
		t.Fatalf("a refused server received %d queries", hits.Load())
	}
}

// The remote agent reads DNS answers by the same rules, so that one check shows one list
// wherever it ran: only records of the type asked, at most 16, within 2,000 characters
// counting each quote twice, a record that does not fit left out, and plain text only.
func TestDNSAnswersFollowTheSharedRules(t *testing.T) {
	txt := func(parts ...string) []byte {
		var data []byte
		for _, part := range parts {
			data = append(append(data, byte(len(part))), part...)
		}
		return record(16, data)
	}
	answersOf := func(kind string, records ...[]byte) (Result, []string) {
		server := dnsServer(t, func(q []byte) []byte { return dnsReply(q, 0, records...) })
		r := dnsCheck(t, newFake(), server, "svc.example.net", kind)
		answers, _ := r.Detail["answers"].([]string)
		return r, answers
	}
	// Other types in the answer section are not listed, whatever they are.
	r, answers := answersOf("A", record(5, []byte("\x04mail\xc0\x0c")), record(1, []byte{203, 0, 113, 7}), record(99, []byte("x")), record(28, netip.MustParseAddr("2001:db8::7").AsSlice()))
	if r.State != "ok" || len(answers) != 1 || answers[0] != "A 203.0.113.7" {
		t.Fatalf("mixed answer: state %q answers %q", r.State, answers)
	}
	// At most 16, and nothing counts the rest.
	var many [][]byte
	for i := 0; i < 40; i++ {
		many = append(many, record(1, []byte{203, 0, 113, byte(i)}))
	}
	r, answers = answersOf("A", many...)
	if _, counted := r.Detail["answers_total"]; r.State != "ok" || len(answers) != 16 || counted {
		t.Fatalf("40 records: state %q, %d answers, detail %v", r.State, len(answers), r.Detail)
	}
	// Text outside printable ASCII, quotes and backslashes become question marks.
	r, answers = answersOf("TXT", txt("v=x \x1b[31m caf\xc3\xa9", `say "hi" \ bye`))
	if r.State != "ok" || len(answers) != 1 || answers[0] != `TXT "v=x ?[31m caf??" "say ?hi? ? bye"` {
		t.Fatalf("TXT: state %q answers %q", r.State, answers)
	}
	// 2,000 characters in all, a quote counted twice. Each of these is cut to 200 characters
	// with one quote, so costs 201: nine fit (1,809), the tenth does not, and a short one
	// after it still does.
	long := txt(strings.Repeat("a", 250))
	r, answers = answersOf("TXT", long, long, long, long, long, long, long, long, long, long, txt("short"))
	total := 0
	for _, a := range answers {
		total += len(a) + strings.Count(a, `"`)
	}
	if r.State != "ok" || len(answers) != 10 || answers[9] != `TXT "short"` || total != 9*201+13 {
		t.Fatalf("budget: state %q, %d answers costing %d", r.State, len(answers), total)
	}
	// One answer is at most 200 characters, type included, cut before it is counted. The
	// agent's own vector: 420 empty strings.
	r, answers = answersOf("TXT", record(16, make([]byte, 420)))
	if r.State != "ok" || len(answers) != 1 || len(answers[0]) != 200 || !strings.HasPrefix(answers[0], `TXT "" ""`) {
		t.Fatalf("long TXT: state %q answers %q", r.State, answers)
	}
	// So a record of any size has a place: one of 2,500 characters is listed, cut.
	huge := txt(strings.Repeat("c", 250), strings.Repeat("d", 250), strings.Repeat("e", 250), strings.Repeat("f", 250), strings.Repeat("g", 250), strings.Repeat("h", 250), strings.Repeat("i", 250), strings.Repeat("j", 250), strings.Repeat("k", 250), strings.Repeat("l", 250))
	r, answers = answersOf("TXT", huge)
	if r.State != "ok" || len(answers) != 1 || answers[0] != `TXT "`+strings.Repeat("c", 195) {
		t.Fatalf("huge TXT: state %q answers %q", r.State, answers)
	}
	// A reply cut short by the server says so, and that is all "truncated" ever means.
	server := dnsServer(t, func(q []byte) []byte { return dnsReply(q, 0x0200, record(1, []byte{203, 0, 113, 7})) })
	if r = dnsCheck(t, newFake(), server, "svc.example.net", "A"); r.State != "ok" || r.Detail["truncated"] != true {
		t.Fatalf("truncated reply: state %q detail %v", r.State, r.Detail)
	}
}

func FuzzDNSParse(f *testing.F) {
	question, _ := dnsQuestion("svc.example.net", 1)
	q, _ := dnsQuery(7, question)
	f.Add(dnsReply(q, 0, record(1, []byte{203, 0, 113, 7})), uint16(1))
	f.Add(dnsReply(q, 0, record(15, []byte("\x00\x0a\x04mail\xc0\x0c"))), uint16(15))
	f.Add(dnsReply(q, 0x0200, record(16, []byte("\x05hello\x05world")), record(6, []byte{0xc0, 12})), uint16(16))
	f.Add([]byte{0, 7, 0x80, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0xc0, 12, 0, 1, 0, 1, 0, 0, 0, 0, 0, 2, 0xc0, 12}, uint16(1))
	f.Add(append(dnsReply(q, 0, record(1, []byte{203, 0, 113, 7})), make([]byte, 5000)...), uint16(1)) // oversized
	f.Fuzz(func(t *testing.T, msg []byte, asked uint16) {
		want := question
		want.Type = dnsmessage.Type(asked)
		reply, err := dnsParse(msg, 7, want)
		if len(msg) > maxDNSReply && err == nil {
			t.Fatalf("a reply of %d bytes was read", len(msg))
		}
		if err != nil {
			return
		}
		cost := 0
		for _, a := range reply.answers {
			cost += len(a) + strings.Count(a, `"`)
			if len(a) > maxAnswerText || printable(a, len(a)) != strings.ReplaceAll(a, `"`, "?") {
				t.Fatalf("answer not plain: %q", a)
			}
		}
		if len(reply.answers) > maxAnswers || cost > maxAnswerChars {
			t.Fatalf("%d answers costing %d", len(reply.answers), cost)
		}
	})
}

// What arrives on the echo socket is anybody's: only a reply with the run's own token counts.
func FuzzEchoReply(f *testing.F) {
	token := []byte("12345678")
	for _, v4 := range []bool{true, false} {
		request, _ := echoRequest(v4, 9, 3, token)
		reply := append([]byte(nil), request...)
		reply[0] = map[bool]byte{true: 0, false: 129}[v4]
		f.Add(reply, v4)
		f.Add(request, v4)
		f.Add(reply[:5], v4)
		other := append([]byte(nil), reply...)
		other[15] ^= 1 // one bit of the token
		f.Add(other, v4)
		f.Add(append(reply, make([]byte, 3000)...), v4) // oversized
	}
	f.Add([]byte{3, 1, 0, 0, 0, 0, 0, 0, 0x45, 0, 0, 28}, true) // destination unreachable
	f.Fuzz(func(t *testing.T, msg []byte, v4 bool) {
		seq, ours := echoReply(msg, v4, token)
		if !ours {
			return
		}
		reply := byte(129)
		if v4 {
			reply = 0
		}
		if len(msg) > maxEchoReply || len(msg) != 8+len(token) || msg[0] != reply || !bytes.Equal(msg[8:], token) ||
			seq != int(binary.BigEndian.Uint16(msg[6:8])) {
			t.Fatalf("accepted % x as reply %d", msg, seq)
		}
	})
}

// --- URLs ---

func FuzzRedirectTarget(f *testing.F) {
	for _, seed := range []string{"/next", "http://203.0.113.10/", "//203.0.113.10/x", "https://user:pw@203.0.113.10/",
		"ftp://203.0.113.10/", "http://[::ffff:127.0.0.1]/", "http://127.1/", "http://0x7f.1/", "\x00", "http://[fe80::1%25eth0]/",
		"http:///nohost", "HTTP://203.0.113.10:65536/", "?q=1", "#frag"} {
		f.Add(seed)
	}
	f.Fuzz(func(t *testing.T, location string) {
		base, _ := parseTarget("http://svc.example.net:8080/start")
		next, err := redirectTarget(base, location)
		if err != nil {
			return
		}
		// Whatever is accepted is a plain http or https URL with a host, a usable port and no credentials.
		if (next.Scheme != "http" && next.Scheme != "https") || next.Hostname() == "" || next.User != nil {
			t.Fatalf("accepted %q as %q", location, next)
		}
		if _, err := portFor(next); err != nil {
			t.Fatalf("accepted %q with port %q", location, next.Port())
		}
	})
}

func TestTargetNumericNamesAreNotTreatedAsAddressesByGuesswork(t *testing.T) {
	// Spellings a C resolver reads as loopback. Here they are names: they go to the resolver
	// in the fake, which does not know them, and nothing is dialled.
	port, hits := victim(t)
	for _, host := range []string{"127.1", "0x7f.0.0.1", "2130706433", "017700000001"} {
		f := newFake()
		r := run(t, f, Check{Kind: "tcp", Target: host, Port: port})
		if r.State == "ok" || len(f.dialed()) != 0 {
			t.Fatalf("%s: state %q dialed %v", host, r.State, f.dialed())
		}
	}
	if quiet(hits) != 0 {
		t.Fatal("victim reached")
	}
}

// --- the production dialer ---

func TestProductionDialerChecksTheAddressAgainAtConnect(t *testing.T) {
	port, hits := victim(t)
	d := NewNetDialer(testGuard(t), "", netip.Prefix{})
	_, err := d.Dial(context.Background(), "tcp", netip.MustParseAddrPort(fmt.Sprintf("127.0.0.1:%d", port)))
	var refused *Refused
	if !errors.As(err, &refused) {
		t.Fatalf("dial to loopback: %v", err)
	}
	_, err = d.Dial(context.Background(), "udp", netip.MustParseAddrPort(fmt.Sprintf("127.0.0.1:%d", port)))
	if !errors.As(err, &refused) {
		t.Fatalf("udp dial to loopback: %v", err)
	}
	_, err = d.Dial(context.Background(), "tcp", netip.MustParseAddrPort(fmt.Sprintf("[::ffff:127.0.0.1]:%d", port)))
	if !errors.As(err, &refused) {
		t.Fatalf("dial to mapped loopback: %v", err)
	}
	if _, err = d.Ping(context.Background(), netip.MustParseAddr("127.0.0.1")); !errors.As(err, &refused) {
		t.Fatalf("ping socket to loopback: %v", err)
	}
	if _, err = d.Dial(context.Background(), "ip4:icmp", netip.MustParseAddrPort("203.0.113.10:0")); err == nil {
		t.Fatal("a raw network was accepted")
	}
	time.Sleep(50 * time.Millisecond)
	if quiet(hits) != 0 {
		t.Fatalf("victim saw %d connections", hits.Load())
	}
	// A run through the production dialer is refused the same way, end to end.
	r := Run(context.Background(), testGuard(t), Check{Kind: "tcp", Target: "localhost", Port: port, Timeout: 2 * time.Second}, d)
	if r.State == "ok" || quiet(hits) != 0 {
		t.Fatalf("localhost: state %q, victim saw %d", r.State, hits.Load())
	}
}

// loopConn carries the check's packets to this host's own loopback address and hands the
// replies back as if they came from the address the check asked for. Only this test uses
// it: it lets the real socket and the real packet format be exercised with no outside host.
type loopConn struct {
	net.PacketConn
	lo    *net.UDPAddr
	asked net.Addr
}

func (c *loopConn) WriteTo(p []byte, to net.Addr) (int, error) {
	c.asked = to
	return c.PacketConn.WriteTo(p, c.lo)
}

func (c *loopConn) ReadFrom(p []byte) (int, net.Addr, error) {
	n, _, err := c.PacketConn.ReadFrom(p)
	return n, c.asked, err
}

func TestPingOnARealUnprivilegedSocket(t *testing.T) {
	for _, c := range []struct {
		name, target, loopback string
		v4                     bool
	}{{"IPv4", "203.0.113.10", "127.0.0.1", true}, {"IPv6", "2001:db8::10", "::1", false}} {
		t.Run(c.name, func(t *testing.T) {
			conn, err := openPing(c.v4)
			if err != nil {
				t.Skipf("this system gives the test no unprivileged ping socket (%v): the packet format is not verified here", err)
			}
			f := newFake()
			f.pingConn = &loopConn{PacketConn: conn, lo: &net.UDPAddr{IP: net.ParseIP(c.loopback)}}
			r := run(t, f, Check{Kind: "ping", Target: c.target, Timeout: 2 * time.Second})
			if r.State != "ok" || *r.LossPct != 0 || r.LatencyMS == nil {
				t.Fatalf("state %q loss %v detail %v", r.State, r.LossPct, r.Detail)
			}
		})
	}
}
