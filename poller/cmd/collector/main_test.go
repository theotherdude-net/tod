package main

import (
	"net/netip"
	"testing"
)

func TestExplicitListener(t *testing.T) {
	for _, addr := range []string{"", "::", "0.0.0.0", "255.255.255.255", "invalid"} {
		if _, err := bindAddress(addr); err == nil {
			t.Fatal("accepted missing or broad address", addr)
		}
	}
	if _, err := bindAddress("127.0.0.1"); err != nil {
		t.Fatal("explicit loopback required for isolated checks")
	}
	if _, err := bindAddress("192.0.2.1"); err != nil {
		t.Fatal(err)
	}
	if !hidden(netip.MustParseAddr("192.0.2.1"), []netip.Prefix{netip.MustParsePrefix("192.0.2.0/24")}) {
		t.Fatal("bridge address accepted")
	}
	if hidden(netip.MustParseAddr("198.51.100.1"), []netip.Prefix{netip.MustParsePrefix("192.0.2.0/24")}) {
		t.Fatal("remote address hidden")
	}
}

func TestIsolatedLinks(t *testing.T) {
	primary := link{"eth0", netip.MustParsePrefix("192.0.2.3/24")}
	vpn := link{"todvpn0", netip.MustParsePrefix("198.51.100.2/24")}
	for _, tc := range []struct {
		links       []link
		enabled, ok bool
	}{
		{[]link{primary}, false, true}, {[]link{primary}, true, false}, {[]link{vpn}, false, false},
		{[]link{primary, vpn}, false, false}, {[]link{vpn, primary}, true, true},
		{[]link{primary, primary}, true, false}, {[]link{vpn, vpn}, true, false},
		{[]link{vpn, primary, primary}, true, false},
		{[]link{primary, {"todvpn0", primary.prefix}}, true, false},
	} {
		if isolated(tc.links, tc.enabled) != tc.ok {
			t.Errorf("wrong link admission: %+v", tc)
		}
	}
}
