package synthetic

import (
	"context"
	"net"
	"net/netip"
	"syscall"
)

// netDialer is the real network. It holds the guard a second time: the operating system
// calls Control with the address of every socket just before it connects, so nothing that
// dials through here can reach a refused address, whatever led to the call.
type netDialer struct {
	guard    *Guard
	tenant   string
	own      netip.Prefix
	resolver *net.Resolver
}

// NewNetDialer returns the network for checks of organization tenant, whose tunnel subnet is own.
func NewNetDialer(g *Guard, tenant string, own netip.Prefix) Dialer {
	return &netDialer{guard: g, tenant: tenant, own: own, resolver: &net.Resolver{PreferGo: true}}
}

// Resolve is handed a name with its final dot, which the resolver takes as fully qualified.
func (d *netDialer) Resolve(ctx context.Context, name string) ([]netip.Addr, error) {
	return d.resolver.LookupNetIP(ctx, "ip", name)
}

func (d *netDialer) Dial(ctx context.Context, network string, to netip.AddrPort) (net.Conn, error) {
	if network != "tcp" && network != "udp" {
		return nil, problem("Only TCP and UDP connections are opened.")
	}
	dialer := net.Dialer{Control: func(_, address string, _ syscall.RawConn) error {
		ap, err := netip.ParseAddrPort(address)
		if err != nil {
			return refuse("This is not an address the server can check.")
		}
		return d.guard.AllowedFor(ap.Addr(), d.tenant, d.own)
	}}
	// to is a literal address, so the dialer resolves nothing.
	return dialer.DialContext(ctx, network, to.String())
}

func (d *netDialer) Ping(_ context.Context, to netip.Addr) (net.PacketConn, error) {
	if err := d.guard.AllowedFor(to, d.tenant, d.own); err != nil {
		return nil, err
	}
	return openPing(to.Unmap().Is4())
}
