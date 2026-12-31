package synthetic

import (
	"crypto/x509"
	"fmt"
	"go/parser"
	"go/token"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"reflect"
	"slices"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// The API stores the detail of an "ok" result only when it differs from the one before, so
// an "ok" detail holds nothing that changes while the target stays as it is: no timing, no
// counter, no date that moves. These are the only keys an "ok" result may carry.
var steadyKeys = map[string][]string{
	"tcp":         {"address"},
	"ping":        {"address"},
	"http":        {"address", "status", "match", "redirects"},
	"dns":         {"server", "record", "rcode", "answers", "truncated"},
	"certificate": {"address", "chain", "names", "names_total", "subject", "issuer", "not_after"},
}

func steady(t *testing.T, kind string, first, second Result) {
	t.Helper()
	if first.State != "ok" || second.State != "ok" {
		t.Fatalf("%s: states %q and %q, details %v and %v", kind, first.State, second.State, first.Detail, second.Detail)
	}
	for key := range first.Detail {
		if !slices.Contains(steadyKeys[kind], key) {
			t.Errorf("%s: an ok detail carries %q: %v", kind, key, first.Detail)
		}
	}
	if !reflect.DeepEqual(first.Detail, second.Detail) {
		t.Errorf("%s: the detail changed between two runs:\n%v\n%v", kind, first.Detail, second.Detail)
	}
}

func TestOKDetailIsTheSameFromRunToRun(t *testing.T) {
	// HTTP: the second response is slower, longer and still what the check expects.
	var requests atomic.Int64
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/" {
			http.Redirect(w, r, "/status", http.StatusFound)
			return
		}
		n := requests.Add(1)
		time.Sleep(time.Duration(n) * 15 * time.Millisecond)
		fmt.Fprint(w, "all systems go", strings.Repeat(".", int(n)*100))
	}))
	defer ts.Close()
	f := newFake()
	web := Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts)), Options: Options{Match: "systems go"}}
	first := run(t, f, web)
	steady(t, "http", first, run(t, f, web))
	if first.Detail["redirects"] != 1 || first.Detail["status"] != 200 || first.Detail["match"] != true || first.LatencyMS == nil {
		t.Fatalf("http detail %v latency %v", first.Detail, first.LatencyMS)
	}

	port, _ := victim(t)
	plain := Check{Kind: "tcp", Target: "203.0.113.10", Port: port}
	steady(t, "tcp", run(t, f, plain), run(t, f, plain))

	// Ping: one run loses a packet, the other none. The loss is in the result, not the detail.
	var pings [2]Result
	for i, drop := range []map[int]bool{{}, {2: true}} {
		g := newFake()
		g.pingConn = &echoConn{drop: drop, replies: make(chan []byte, 8)}
		pings[i] = run(t, g, Check{Kind: "ping", Target: "203.0.113.10", Timeout: time.Second})
	}
	steady(t, "ping", pings[0], pings[1])
	if *pings[0].LossPct != 0 || *pings[1].LossPct != 20 {
		t.Fatalf("loss %v and %v", *pings[0].LossPct, *pings[1].LossPct)
	}

	// DNS: the server hands out the same records in a different order each time.
	var asked atomic.Int64
	server := dnsServer(t, func(q []byte) []byte {
		records := [][]byte{record(1, []byte{203, 0, 113, 9}), record(1, []byte{203, 0, 113, 7}), record(1, []byte{203, 0, 113, 8})}
		turn := int(asked.Add(1)) % 3
		return dnsReply(q, 0, append(records[turn:], records[:turn]...)...)
	})
	one := dnsCheck(t, f, server, "svc.example.net", "A")
	steady(t, "dns", one, dnsCheck(t, f, server, "svc.example.net", "A"))
	want := []string{"A 203.0.113.7", "A 203.0.113.8", "A 203.0.113.9"}
	if !reflect.DeepEqual(one.Detail["answers"], want) || one.Detail["server"] != "198.51.100.53" || one.Detail["record"] != "A" {
		t.Fatalf("dns detail %v", one.Detail)
	}
}

// The certificate's expiry date is steady. The days left are not, so they stay out of "ok".
func TestCertificateOKDetailHoldsTheExpiryDateOnly(t *testing.T) {
	ca := newCA(t)
	now := time.Now()
	leaf, _ := ca.leaf(t, now.Add(60*24*time.Hour), "secure.example.net")
	first := certResult([]*x509.Certificate{leaf}, "secure.example.net", 14, now, ca.pool)
	later := certResult([]*x509.Certificate{leaf}, "secure.example.net", 14, now.Add(3*24*time.Hour), ca.pool)
	first.Detail["address"], later.Detail["address"] = "203.0.113.10", "203.0.113.10"
	steady(t, "certificate", settle(first), settle(later))
	if first.Detail["not_after"] != leaf.NotAfter.UTC().Format(time.RFC3339) {
		t.Fatalf("detail %v", first.Detail)
	}
	// A certificate inside its warning says how long is left.
	soon, _ := ca.leaf(t, now.Add(10*24*time.Hour+time.Hour), "secure.example.net")
	warned := settle(certResult([]*x509.Certificate{soon}, "secure.example.net", 14, now, ca.pool))
	if warned.State != "fail" || warned.Detail["days_left"] != 10 {
		t.Fatalf("state %q detail %v", warned.State, warned.Detail)
	}
}

// A result that is not "ok" keeps what helps to explain it.
func TestHTTPFailureKeepsItsTimings(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
		fmt.Fprint(w, "down")
	}))
	defer ts.Close()
	r := run(t, newFake(), Check{Kind: "http", Target: fmt.Sprintf("http://203.0.113.10:%d/", portOf(t, ts))})
	if r.State != "fail" {
		t.Fatalf("state %q", r.State)
	}
	for _, key := range []string{"connect_ms", "first_byte_ms", "bytes", "status", "address"} {
		if _, ok := r.Detail[key]; !ok {
			t.Errorf("a failed check lacks %s: %v", key, r.Detail)
		}
	}
}

// What an operator typed may hold spaces, quotes or letters outside ASCII. They leave as
// percent-encoded bytes, and what was already encoded is left as it was.
func TestHTTPPathAndQueryArePercentEncoded(t *testing.T) {
	var line seen[string]
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { line.set(r.RequestURI) }))
	defer ts.Close()
	base := "http://203.0.113.10:" + strconv.Itoa(portOf(t, ts))
	for target, sent := range map[string]string{
		"/a b/ü?q=a b&x=ü":             "/a%20b/%C3%BC?q=a%20b&x=%C3%BC",
		`/p?q="<x>"&y={1}|^` + "`":     "/p?q=%22%3Cx%3E%22&y=%7B1%7D%7C%5E%60",
		"/done%20already?q=%C3%BC+b":   "/done%20already?q=%C3%BC+b",
		"/odd?q=100%&r=%zz&s=%4":       "/odd?q=100%25&r=%25zz&s=%254",
		"/slash%2Fkept?next=/a/b?c=d":  "/slash%2Fkept?next=/a/b?c=d",
		"?only=query here#and-no-more": "/?only=query%20here",
	} {
		line.set("")
		r := run(t, newFake(), Check{Kind: "http", Target: base + target})
		if got := line.get(); r.State != "ok" || got != sent {
			t.Errorf("%q: state %q, request line %q, want %q (detail %v)", target, r.State, got, sent, r.Detail)
		}
	}
}

// The poller may use four packages of golang.org/x/net and no other.
func TestOnlyTheApprovedNetworkPackagesAreImported(t *testing.T) {
	approved := []string{
		"golang.org/x/net/dns/dnsmessage", "golang.org/x/net/icmp",
		"golang.org/x/net/ipv4", "golang.org/x/net/ipv6",
	}
	files, used := 0, map[string]bool{}
	err := filepath.WalkDir("../..", func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() || !strings.HasSuffix(path, ".go") {
			return err
		}
		file, err := parser.ParseFile(token.NewFileSet(), path, nil, parser.ImportsOnly)
		if err != nil {
			return err
		}
		files++
		for _, spec := range file.Imports {
			name, _ := strconv.Unquote(spec.Path.Value)
			if name != "golang.org/x/net" && !strings.HasPrefix(name, "golang.org/x/net/") {
				continue
			}
			used[name] = true
			if !slices.Contains(approved, name) {
				t.Errorf("%s imports %s, which is not approved for the poller", path, name)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	// The walk must have seen the module, and this package must be using the approved ones.
	if files < 50 || !used["golang.org/x/net/dns/dnsmessage"] || !used["golang.org/x/net/icmp"] {
		t.Fatalf("read %d files and found %v", files, used)
	}
}
