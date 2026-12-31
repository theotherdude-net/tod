package session

import (
	"encoding/base64"
	"io"
	"net"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestTunnelRelayAuthenticatesAndForwards(t *testing.T) {
	upstream, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = upstream.Close() }()
	secret := []byte(strings.Repeat("a", 32))
	got := make(chan error, 1)
	go func() {
		conn, err := upstream.Accept()
		if err != nil {
			got <- err
			return
		}
		defer func() { _ = conn.Close() }()
		buf := make([]byte, 36)
		_, err = io.ReadFull(conn, buf)
		if err == nil && string(buf) != string(secret)+"ping" {
			err = io.ErrUnexpectedEOF
		}
		if err == nil {
			_, err = conn.Write([]byte("pong"))
		}
		got <- err
	}()
	host, portText, _ := net.SplitHostPort(upstream.Addr().String())
	port, _ := strconv.Atoi(portText)
	relay, err := newTunnelRelay(host, port, base64.RawURLEncoding.EncodeToString(secret))
	if err != nil {
		t.Fatal(err)
	}
	defer relay.Close()
	if addr := relay.Addr().(*net.TCPAddr); !addr.IP.IsLoopback() {
		t.Fatalf("listener is not loopback: %v", addr)
	}
	client, err := net.Dial("tcp", relay.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = client.Close() }()
	if err := client.SetDeadline(time.Now().Add(3 * time.Second)); err != nil {
		t.Fatal(err)
	}
	if _, err := client.Write([]byte("ping")); err != nil {
		t.Fatal(err)
	}
	response := make([]byte, 4)
	if _, err := io.ReadFull(client, response); err != nil {
		t.Fatal(err)
	}
	if string(response) != "pong" {
		t.Fatalf("reply: %q", response)
	}
	if err := <-got; err != nil {
		t.Fatal(err)
	}
	relay.Close()
	if _, err := net.DialTimeout("tcp", relay.Addr().String(), 100*time.Millisecond); err == nil {
		t.Fatal("relay still accepts after close")
	}
}

func TestTunnelRelayRejectsMissingCapability(t *testing.T) {
	for _, token := range []string{"", "bad", base64.RawURLEncoding.EncodeToString(make([]byte, 31))} {
		if relay, err := newTunnelRelay("127.0.0.1", 8291, token); err == nil {
			relay.Close()
			t.Fatalf("accepted invalid capability of length %d", len(token))
		}
	}
}
