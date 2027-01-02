package synthetic

import (
	"crypto/tls"
	"net"
	"testing"
	"time"
)

func TestCertificateReportsExpiryWithoutAcceptingAnUntrustedHandshake(t *testing.T) {
	ca := newCA(t)
	expires := time.Now().Add(48 * time.Hour)
	_, pair := ca.leaf(t, expires, "monitor.example.org")
	listener, err := tls.Listen("tcp", "127.0.0.1:0", &tls.Config{
		MinVersion:   tls.VersionTLS12,
		Certificates: []tls.Certificate{pair},
	})
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	handshake := make(chan error, 1)
	go func() {
		conn, err := listener.Accept()
		if err != nil {
			handshake <- err
			return
		}
		defer conn.Close()
		handshake <- conn.(*tls.Conn).HandshakeContext(t.Context())
	}()

	f := newFake()
	f.name("monitor.example.org", "198.51.100.41")
	port := listener.Addr().(*net.TCPAddr).Port
	result := run(t, f, Check{Kind: "certificate", Target: "monitor.example.org", Port: port})
	want(t, result, "fail", "certificate")
	if result.Detail["not_after"] != expires.UTC().Truncate(time.Second).Format(time.RFC3339) {
		t.Fatalf("missing expiry evidence: %v", result.Detail)
	}
	select {
	case err := <-handshake:
		if err == nil {
			t.Fatal("untrusted certificate completed the handshake")
		}
	case <-time.After(3 * time.Second):
		t.Fatal("certificate check did not finish the handshake")
	}
}
