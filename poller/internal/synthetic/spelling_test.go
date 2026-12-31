package synthetic

import (
	"fmt"
	"log/slog"
	"net/netip"
	"reflect"
	"strings"
	"testing"
)

// A stored target may predate any rule the API applies today, so the runner reads it
// strictly itself. None of these may reach the resolver or a socket.
func TestTargetsThatAreRefusedByTheirSpelling(t *testing.T) {
	port, hits := victim(t)
	for _, host := range []string{
		// Forms a C resolver reads as an address. Here a name never ends in a number.
		"127.1", "127.0.1", "0x7f.1", "0x7f.0.0.1", "0177.0.0.1", "10.1", "2130706433", "0x7f000001", "017700000001",
		"svc.example.0x7f", "svc.example.net.127",
		// Names for this host itself.
		"localhost", "LOCALHOST", "localhost.", "db.localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback",
		// Not names at all.
		"", ".", "..", "svc..example.net", "svc.example.net..", "sv c.example.net", "svc.example.net/x",
		"svc\t.example.net", "svc.exämple.net", "svc.example.net\x00", "user@svc.example.net", "svc.example.net:80",
		"-", "a." + strings.Repeat("a", 64) + ".net", strings.Repeat("a.", 127) + "net",
		// Zones.
		"fe80::1%eth0", "fe80::1%25eth0", "2001:db8::1%eth0", "203.0.113.10%eth0",
	} {
		for _, c := range []Check{
			{Kind: "tcp", Target: host, Port: port},
			{Kind: "ping", Target: host},
			{Kind: "certificate", Target: host, Port: port},
		} {
			f := newFake()
			f.pingConn = &echoConn{replies: make(chan []byte, 8)}
			// Were the name looked up, it would lead to the victim.
			f.name(strings.TrimSuffix(host, "."), "203.0.113.10")
			r := run(t, f, c)
			if r.State != "error" || len(f.resolves) != 0 || len(f.dialed()) != 0 || len(f.pings) != 0 {
				t.Errorf("%s %q: state %q, resolved %v, dialled %v, pinged %v, detail %v", c.Kind, host, r.State, f.resolves, f.dialed(), f.pings, r.Detail)
			}
		}
	}
	// The same address written out in full is read as the address it is, and refused as that.
	for _, host := range []string{"127.0.0.1.", "::1", "[::1]"} {
		f := newFake()
		if r := run(t, f, Check{Kind: "tcp", Target: host, Port: port}); r.State != "error" || len(f.dialed()) != 0 {
			t.Errorf("%q: state %q dialled %v", host, r.State, f.dialed())
		}
	}
	if quiet(hits) != 0 {
		t.Fatalf("the victim was reached %d times", hits.Load())
	}
}

// Upper case and a trailing dot name the same host. The resolver is asked for the name
// with its final dot, which stops it from trying the server's own search domains.
func TestNamesAreNormalizedAndResolvedAsFullyQualified(t *testing.T) {
	port, hits := victim(t)
	for _, host := range []string{"svc.example.net", "SVC.Example.NET", "svc.example.net.", "xn--exmple-cua.example.net", "db"} {
		f := newFake()
		lower := map[string]string{"SVC.Example.NET": "svc.example.net", "svc.example.net.": "svc.example.net"}[host]
		if lower == "" {
			lower = host
		}
		f.name(lower, "203.0.113.10")
		r := run(t, f, Check{Kind: "tcp", Target: host, Port: port})
		if r.State != "ok" || len(f.resolves) != 1 || f.resolves[lower] != 1 || len(f.unrooted) != 0 {
			t.Errorf("%q: state %q, resolver asked %v, detail %v", host, r.State, f.resolves, r.Detail)
		}
	}
	if hits.Load() == 0 {
		t.Fatal("no check connected")
	}
}

// The runner reads the stored URL itself and connects only to the host its own reading
// finds. A URL it cannot read plainly is not requested at all.
func TestURLsAreReadByTheRunnerItself(t *testing.T) {
	port, hits := victim(t)
	at := func(format string) string { return fmt.Sprintf(format, port) }
	for _, target := range []string{
		at("http://exa\tmple.net:%d/"), at(" http://svc.example.net:%d/"), at("http://svc.example.net:%d/a\r\nHost: x"),
		at(`http://svc.example.net\@127.0.0.1:%d/`), at("http://svc.example.net@127.0.0.1:%d/"),
		at("http://:secret@127.0.0.1:%d/"), "http://[::1", at("http://[::1]:%d/"), at("http://[fe80::1%%25eth0]:%d/"),
		at("http://127.0.0.1:%d/"), at("http://127.1:%d/"), at("http://localhost:%d/"), at("http://0x7f000001:%d/"),
		"http://svc.example.net:0/", "http://svc.example.net:/", "http://203.0.113.10:0/", "http://203.0.113.10:/", "http://svc.example.net:65536/", "http:///path",
		at("//svc.example.net:%d/"), at("svc.example.net:%d"), "file:///etc/hostname", "gopher://svc.example.net/", "unix:///run/x.sock",
	} {
		f := newFake()
		f.name("svc.example.net", "127.0.0.1")
		r := run(t, f, Check{Kind: "http", Target: target})
		if r.State != "error" || len(f.dialed()) != 0 {
			t.Errorf("%q: state %q dialled %v detail %v", target, r.State, f.dialed(), r.Detail)
		}
	}
	// What follows # never names the host: this goes to svc.example.net and nowhere else.
	f := newFake()
	f.name("svc.example.net", "203.0.113.10")
	r := run(t, f, Check{Kind: "http", Target: at("http://svc.example.net:%d#@127.0.0.1/")})
	if got := f.dialed(); len(got) != 1 || got[0] != at("tcp 203.0.113.10:%d") {
		t.Fatalf("state %q dialled %v", r.State, got)
	}
	if n := settled(hits, 1); n != 1 {
		t.Fatalf("the victim saw %d connections, want the one to the named host", n)
	}
}

func TestAPortOutsideTheRangeIsRefused(t *testing.T) {
	for _, c := range []Check{
		{Kind: "tcp", Target: "203.0.113.10"},
		{Kind: "tcp", Target: "203.0.113.10", Port: -1},
		{Kind: "tcp", Target: "203.0.113.10", Port: 65536},
		{Kind: "certificate", Target: "203.0.113.10", Port: -1},
		{Kind: "certificate", Target: "203.0.113.10", Port: 65536},
	} {
		f := newFake()
		if r := run(t, f, c); r.State != "error" || len(f.dialed()) != 0 {
			t.Errorf("%s port %d: state %q dialled %v", c.Kind, c.Port, r.State, f.dialed())
		}
	}
}

// A name that leads to a refused address reads exactly like a name that does not exist, so
// a check cannot be used to learn which internal names resolve. The poller's own log says
// what happened.
func TestARefusedNameReadsLikeANameThatLeadsNowhere(t *testing.T) {
	var log lockedBuffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&log, nil)))
	t.Cleanup(func() { slog.SetDefault(previous) })
	port, hits := victim(t)
	for _, kind := range []string{"tcp", "certificate", "ping", "http"} {
		results := map[string]Result{}
		for _, name := range []string{"gone.example.net", "empty.example.net", "postgres", "mixed.example.net", "tunnel.example.net", "meta.example.net"} {
			f := newFake()
			f.pingConn = &echoConn{replies: make(chan []byte, 8)}
			f.answers["empty.example.net"] = [][]netip.Addr{{}}
			f.name("postgres", "172.30.250.5")
			f.name("mixed.example.net", "203.0.113.10", "127.0.0.1")
			f.name("tunnel.example.net", "10.10.8.2")
			f.name("meta.example.net", "169.254.169.254")
			c := Check{Kind: kind, Target: name, Port: port}
			if kind == "http" {
				c = Check{Kind: kind, Target: fmt.Sprintf("http://%s:%d/", name, port)}
			}
			results[name] = run(t, f, c)
			if len(f.dialed()) != 0 || len(f.pings) != 0 {
				t.Fatalf("%s %s: dialled %v pinged %v", kind, name, f.dialed(), f.pings)
			}
		}
		for name, r := range results {
			if !reflect.DeepEqual(r, results["gone.example.net"]) || r.State != "fail" || r.Detail["reason"] != reasonName {
				t.Errorf("%s %s reads %q %v, a name that does not exist reads %q %v", kind, name, r.State, r.Detail, results["gone.example.net"].State, results["gone.example.net"].Detail)
			}
		}
	}
	if quiet(hits) != 0 {
		t.Fatal("the victim was reached")
	}
	said := log.String()
	for _, reason := range []string{"reserved", "points at the server itself", "another organization", "metadata"} {
		if !strings.Contains(said, reason) {
			t.Errorf("the log does not say %q:\n%s", reason, said)
		}
	}
	if !strings.Contains(said, "check_id=00000000-0000-4000-8000-0000000000c1") {
		t.Errorf("the log does not name the check:\n%s", said)
	}
}
