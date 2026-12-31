// Package synthetic runs service checks from the server: ping, TCP, HTTP, DNS and certificate.
//
// An operator names the target, and a name can resolve to anything. The guard in this file
// is what keeps a check away from TOD's own services and from other organizations. It is
// applied to every resolved address immediately before the connection is opened.
package synthetic

import (
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/netip"
	"slices"
	"strings"
)

// Refused says why the guard will not let a check reach an address.
type Refused struct{ Reason string }

func (r *Refused) Error() string { return r.Reason }

func refuse(reason string) error { return &Refused{Reason: reason} }

// tunnelSpace is the WireGuard range every organization shares. The API holds the same
// range in require_allowed_network. Inside it an organization may reach its own subnet only.
var tunnelSpace = netip.MustParsePrefix("10.10.0.0/16")

var (
	// fd00:ec2::254 is an instance metadata address. Its range and fd20:ce::/32 are
	// refused whole.
	metadata6 = []netip.Prefix{netip.MustParsePrefix("fd00:ec2::/32"), netip.MustParsePrefix("fd20:ce::/32")}
	// Metadata services that some hosting providers keep outside the link-local range.
	metadata4 = []netip.Addr{
		netip.MustParseAddr("100.100.100.200"),
		netip.MustParseAddr("192.0.0.192"),
		netip.MustParseAddr("168.63.129.16"),
	}
	thisNetwork   = netip.MustParsePrefix("0.0.0.0/8")
	broadcast     = netip.MustParseAddr("255.255.255.255")
	compatible    = netip.MustParsePrefix("::/96")
	translated    = netip.MustParsePrefix("::ffff:0:0:0/96")
	nat64         = netip.MustParsePrefix("64:ff9b::/96")
	localNAT64    = netip.MustParsePrefix("64:ff9b:1::/48")
	futureUse     = netip.MustParsePrefix("240.0.0.0/4")
	sixToFour     = netip.MustParsePrefix("2002::/16")
	teredo        = netip.MustParsePrefix("2001::/32")
	reasonGeneral = "This address is reserved and cannot be checked from the server."
)

// Guard holds the networks the operator reserved for TOD itself.
// A nil or zero Guard refuses every address.
type Guard struct {
	ready    bool
	fault    string
	reserved []netip.Prefix
	// Site networks behind tunnel peers, each allotted to one organization.
	sites      []siteRoute
	sitesFault string
}

type siteRoute struct {
	owner  string
	prefix netip.Prefix
}

// Fault says, for the log, why the guard refuses everything. It is "" for a guard that works.
func (g *Guard) Fault() string {
	switch {
	case g == nil || !g.ready && g.fault == "":
		return "the guard was not set up"
	case g.ready:
		return g.sitesFault
	}
	return g.fault
}

// closed says, for the operator, why no check can run at all. It is "" for a guard that works.
func (g *Guard) closed() string {
	switch {
	case g == nil || !g.ready:
		return "The server's reserved networks are not configured, so no check can run from it."
	case g.sitesFault != "":
		return "The server's table of site networks cannot be read, so no check can run from it."
	}
	return ""
}

// WithSiteRoutes adds the table of site networks the API reads from TOD_VPN_SITE_ROUTES: a
// JSON object from an organization's id to the networks allotted to it. An address inside
// an allotted network may be checked by that organization only. Unset or blank is an empty
// table. When the table cannot be read, nobody's site networks are known, so nothing can
// be checked until it is put right.
func (g *Guard) WithSiteRoutes(raw string) *Guard {
	if g == nil {
		return nil
	}
	g.sites, g.sitesFault = nil, ""
	sites, err := parseSiteRoutes(raw)
	if err != nil {
		g.sitesFault = "the table of site networks cannot be read: " + err.Error()
		return g
	}
	g.sites = sites
	return g
}

// parseSiteRoutes reads the table as strictly as the API does: an object of lists of
// networks with no host bits set. A bare address is one host.
func parseSiteRoutes(raw string) ([]siteRoute, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return nil, nil
	}
	// Read key by key: a plain decode keeps only the last of two lists under one id.
	dec := json.NewDecoder(strings.NewReader(raw))
	if open, err := dec.Token(); err != nil || open != json.Delim('{') {
		return nil, problem("it is not a JSON object")
	}
	var out []siteRoute
	seen := map[string]bool{}
	for dec.More() {
		key, err := dec.Token()
		owner, isText := key.(string)
		var value json.RawMessage
		if err != nil || !isText || dec.Decode(&value) != nil {
			return nil, problem("it is not a JSON object")
		}
		if seen[owner] {
			return nil, problem("an organization is listed twice")
		}
		seen[owner] = true
		var items []string
		if !strings.HasPrefix(strings.TrimSpace(string(value)), "[") || json.Unmarshal(value, &items) != nil {
			return nil, problem("an organization's networks are not a list of text")
		}
		for _, item := range items {
			prefix, err := netip.ParsePrefix(item)
			if err != nil {
				addr, addrErr := netip.ParseAddr(item)
				if addrErr != nil || addr.Zone() != "" {
					return nil, fmt.Errorf("%q is not a network", printable(item, 60))
				}
				prefix = netip.PrefixFrom(addr, addr.BitLen())
			}
			if prefix != prefix.Masked() {
				return nil, fmt.Errorf("%q has bits set beyond its prefix length", printable(item, 60))
			}
			out = append(out, siteRoute{owner: owner, prefix: normal(prefix)})
		}
	}
	if _, err := dec.Token(); err != nil {
		return nil, problem("it is not a JSON object")
	}
	if _, err := dec.Token(); err != io.EOF {
		return nil, problem("it is not a JSON object")
	}
	return out, nil
}

// site applies the table of site networks to an address that passed the other rules.
func (g *Guard) site(ip netip.Addr, tenant string) error {
	for _, s := range g.sites {
		// Inside a network allotted to anyone else, including one that overlaps the
		// organization's own, the address is refused, in words that do not say whose it is.
		if s.prefix.Contains(ip) && (tenant == "" || s.owner != tenant) {
			return refuse(reasonGeneral)
		}
	}
	return nil
}

// NewGuard reads the operator's deny list, the comma-separated networks the API reads from
// TOD_DEVICE_DENY_CIDRS, and adds the networks this process is attached to. A missing or
// unreadable list gives a guard that refuses everything: without it the service networks
// are unknown. So does an empty set of attached networks: every host has at least its
// loopback network, so an empty set means they were not read.
//
// A reserved network is refused for every organization, including one whose own tunnel
// subnet lies inside it.
func NewGuard(denyCIDRs string, attached []netip.Prefix) *Guard {
	g := &Guard{}
	for _, item := range strings.Split(denyCIDRs, ",") {
		item = strings.TrimSpace(item)
		if item == "" {
			continue
		}
		prefix, err := netip.ParsePrefix(item)
		if err != nil {
			addr, addrErr := netip.ParseAddr(item)
			if addrErr != nil || addr.Zone() != "" {
				return &Guard{fault: fmt.Sprintf("the list of reserved networks holds %q, which is not a network such as 172.30.250.0/24", printable(item, 60))}
			}
			prefix = netip.PrefixFrom(addr, addr.BitLen())
		}
		g.reserved = append(g.reserved, normal(prefix))
	}
	if len(g.reserved) == 0 {
		return &Guard{fault: "the list of reserved networks is not set"}
	}
	if len(attached) == 0 {
		return &Guard{fault: "this server's own networks could not be read"}
	}
	for _, prefix := range attached {
		if !prefix.IsValid() {
			return &Guard{fault: "this server's own networks could not be read"}
		}
		g.reserved = append(g.reserved, normal(prefix))
	}
	g.ready = true
	return g
}

// normal drops host bits and turns an IPv4-mapped network into its IPv4 form.
func normal(p netip.Prefix) netip.Prefix {
	if addr := p.Addr(); addr.Is4In6() && p.Bits() >= 96 {
		p = netip.PrefixFrom(addr.Unmap(), p.Bits()-96)
	}
	return p.Masked()
}

// AttachedNetworks lists the networks on this host's own interfaces. In a container these
// are the service networks, including ones whose range the operator never chose.
func AttachedNetworks() ([]netip.Prefix, error) {
	addrs, err := net.InterfaceAddrs()
	if err != nil {
		return nil, err
	}
	var out []netip.Prefix
	for _, a := range addrs {
		ipnet, ok := a.(*net.IPNet)
		if !ok {
			continue
		}
		if prefix, err := netip.ParsePrefix(ipnet.String()); err == nil {
			out = append(out, prefix)
		}
	}
	return out, nil
}

// Allowed is AllowedFor without an organization: every allotted site network is refused.
func (g *Guard) Allowed(ip netip.Addr, own netip.Prefix) error { return g.AllowedFor(ip, "", own) }

// AllowedFor reports whether a check owned by organization tenant, whose tunnel subnet is
// own, may connect to ip. own is the zero Prefix when the organization has no tunnel.
//
// Refused: loopback, link-local, multicast, broadcast, unspecified, "this network" and
// future-use addresses, the cloud metadata addresses, the reserved networks, every tunnel
// subnet but the organization's own, any address with a zone, the local-use translation
// prefix 64:ff9b:1::/48, and any IPv6 address that carries a refused IPv4 address (mapped,
// compatible, translated, NAT64, 6to4, Teredo, ISATAP). A site network allotted to another
// organization is refused too.
func (g *Guard) AllowedFor(ip netip.Addr, tenant string, own netip.Prefix) error {
	if reason := g.closed(); reason != "" {
		return refuse(reason)
	}
	if !ip.IsValid() || ip.Zone() != "" {
		return refuse("This is not an address the server can check.")
	}
	ip = ip.Unmap()
	if ip.Is4() {
		return g.allowed4(ip, tenant, own)
	}
	switch {
	case ip.IsLoopback() || ip.IsUnspecified():
		return refuse("This address points at the server itself.")
	case ip.IsLinkLocalUnicast() || metadata6[0].Contains(ip) || metadata6[1].Contains(ip):
		return refuse("Link-local and metadata addresses cannot be checked from the server.")
	case ip.IsMulticast():
		return refuse("Multicast addresses cannot be checked.")
	case localNAT64.Contains(ip):
		// Where it leads depends on a translator this server knows nothing about.
		return refuse(reasonGeneral)
	}
	for _, reserved := range g.reserved {
		if reserved.Contains(ip) {
			return refuse(reasonGeneral)
		}
	}
	for _, inner := range embedded(ip) {
		if err := g.allowed4(inner, tenant, own); err != nil {
			return err
		}
	}
	return g.site(ip, tenant)
}

func (g *Guard) allowed4(ip netip.Addr, tenant string, own netip.Prefix) error {
	switch {
	case ip.IsLoopback() || thisNetwork.Contains(ip):
		return refuse("This address points at the server itself.")
	case ip.IsLinkLocalUnicast() || slices.Contains(metadata4, ip): // 169.254.0.0/16 holds 169.254.169.254
		return refuse("Link-local and metadata addresses cannot be checked from the server.")
	case ip.IsMulticast() || ip == broadcast:
		return refuse("Multicast and broadcast addresses cannot be checked.")
	case futureUse.Contains(ip):
		return refuse(reasonGeneral)
	}
	for _, reserved := range g.reserved {
		if reserved.Contains(ip) {
			return refuse(reasonGeneral)
		}
	}
	if err := g.site(ip, tenant); err != nil {
		return err
	}
	if tunnelSpace.Contains(ip) {
		// One organization's subnet is a /24 or smaller inside the shared space.
		own = own.Masked()
		if !own.IsValid() || own.Bits() < 24 || !tunnelSpace.Contains(own.Addr()) || !own.Contains(ip) {
			return refuse("This tunnel address belongs to another organization.")
		}
	}
	return nil
}

// embedded returns the IPv4 addresses an IPv6 address carries in a transition format.
func embedded(ip netip.Addr) []netip.Addr {
	b := ip.As16()
	four := func(at int) netip.Addr { return netip.AddrFrom4([4]byte(b[at : at+4])) }
	var out []netip.Addr
	switch {
	case compatible.Contains(ip), translated.Contains(ip), nat64.Contains(ip):
		out = append(out, four(12))
	case sixToFour.Contains(ip):
		out = append(out, four(2))
	case teredo.Contains(ip):
		// Server address, then the client address with every bit inverted.
		out = append(out, four(4), netip.AddrFrom4([4]byte{^b[12], ^b[13], ^b[14], ^b[15]}))
	}
	// ISATAP: an interface identifier of 0000:5efe or 0200:5efe followed by the IPv4 address.
	if (b[8] == 0 || b[8] == 2) && b[9] == 0 && b[10] == 0x5e && b[11] == 0xfe {
		out = append(out, four(12))
	}
	return out
}
