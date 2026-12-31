package synthetic

import (
	"net/netip"
	"testing"
	"time"
)

func TestCheckFromRow(t *testing.T) {
	port, subnet := int32(8443), "10.10.7.0/24"
	c, err := checkFromRow("id", "org", "http", "https://svc.example.net/", nil,
		[]byte(`{"method":"HEAD","status":204,"match":"ok"}`), 60, 5, &subnet)
	if err != nil {
		t.Fatal(err)
	}
	want := Check{ID: "id", TenantID: "org", Kind: "http", Target: "https://svc.example.net/",
		Options:  Options{Method: "HEAD", Status: 204, Match: "ok"},
		Interval: time.Minute, Timeout: 5 * time.Second, Tunnel: netip.MustParsePrefix("10.10.7.0/24")}
	if c != want {
		t.Fatalf("got %+v", c)
	}
	c, _ = checkFromRow("id", "org", "certificate", "svc.example.net", &port, []byte(`{"warn_days":30}`), 300, 10, nil)
	if c.Port != 8443 || c.Options.WarnDays != 30 || c.Tunnel.IsValid() {
		t.Fatalf("got %+v", c)
	}
	c, _ = checkFromRow("id", "org", "dns", "svc.example.net", nil, []byte(`{"server":"203.0.113.53","record":"MX"}`), 30, 1, nil)
	if c.Options.Server != "203.0.113.53" || c.Options.Record != "MX" {
		t.Fatalf("got %+v", c)
	}
}

// The database holds these inside the API's limits. The runner holds them there too, so a
// row written some other way cannot make a check run every millisecond or never end.
func TestCheckFromRowHoldsTheLimits(t *testing.T) {
	for _, c := range []struct {
		interval, timeout int32
		wantI, wantT      time.Duration
	}{
		{0, 0, 30 * time.Second, time.Second},
		{-5, -5, 30 * time.Second, time.Second},
		{1, 60, 30 * time.Second, 10 * time.Second},
		{86400, 10, time.Hour, 10 * time.Second},
		{45, 3, 45 * time.Second, 3 * time.Second},
	} {
		got, err := checkFromRow("id", "org", "tcp", "203.0.113.10", nil, nil, c.interval, c.timeout, nil)
		if err != nil || got.Interval != c.wantI || got.Timeout != c.wantT {
			t.Errorf("interval %d timeout %d: got %v and %v, error %v", c.interval, c.timeout, got.Interval, got.Timeout, err)
		}
	}
	bad := int32(70000)
	if _, err := checkFromRow("id", "org", "tcp", "203.0.113.10", &bad, nil, 60, 5, nil); err == nil {
		t.Error("port 70000 accepted")
	}
	if _, err := checkFromRow("id", "org", "http", "http://203.0.113.10/", nil, []byte(`{"method":`), 60, 5, nil); err == nil {
		t.Error("broken options accepted")
	}
	// A tunnel subnet that cannot be read is no tunnel: the tunnel space stays closed.
	for _, subnet := range []string{"", "tunnel", "10.10.7.0/33"} {
		c, err := checkFromRow("id", "org", "tcp", "10.10.7.2", nil, nil, 60, 5, &subnet)
		if err != nil || c.Tunnel.IsValid() {
			t.Errorf("subnet %q: tunnel %v error %v", subnet, c.Tunnel, err)
		}
	}
}
