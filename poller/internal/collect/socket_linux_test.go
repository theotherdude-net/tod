package collect

import (
	"bytes"
	"fmt"
	"net"
	"testing"
	"time"
)

func TestLinuxSocketDrops(t *testing.T) {
	addr := &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)}
	conn, err := net.ListenUDP("udp4", addr)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	if err = conn.SetReadBuffer(4096); err != nil {
		t.Fatal(err)
	}
	sock, err := Track(conn, "syslog")
	if err != nil {
		t.Fatal(err)
	}
	c := NewControl(time.Now())
	for range 1024 {
		if _, err = conn.WriteToUDP([]byte("fixture"), conn.LocalAddr().(*net.UDPAddr)); err != nil {
			t.Fatal(err)
		}
	}
	for range 2 {
		if err = c.Health.Sample([]*Socket{sock}); err != nil {
			t.Fatal(err)
		}
	}
	if sock.previous == 0 || sock.previous >= 1024 || !bytes.Contains(c.Health.Frame(), fmt.Appendf(nil, `"count":%d}`, sock.previous)) {
		t.Fatal("missing or repeated kernel drops", sock.previous)
	}
	t.Logf("1024 local sends, %d kernel drops", sock.previous)
}
