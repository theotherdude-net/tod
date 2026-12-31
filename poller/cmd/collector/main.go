// Command collector runs the optional UDP ingress without database or device access.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net"
	"net/netip"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/nats-io/nats.go"
	"github.com/theotherdude-net/tod/poller/internal/collect"
)

func bindAddress(value string) (netip.Addr, error) {
	a, err := netip.ParseAddr(value)
	if err != nil || !a.Is4() || (!a.IsGlobalUnicast() && !a.IsLoopback()) {
		return netip.Addr{}, errors.New("explicit IPv4 bind address required")
	}
	return a, nil
}

func hidden(ip netip.Addr, local []netip.Prefix) bool {
	if !ip.IsGlobalUnicast() || len(local) == 0 {
		return true
	}
	for _, p := range local {
		if p.Contains(ip) {
			return true
		}
	}
	return false
}

type link struct {
	name   string
	prefix netip.Prefix
}

func isolated(links []link, vpn bool) bool {
	if !vpn {
		return len(links) == 1 && links[0].name != collect.VPNDevice
	}
	return len(links) == 2 && (links[0].name == collect.VPNDevice) != (links[1].name == collect.VPNDevice) && !links[0].prefix.Overlaps(links[1].prefix)
}

func run(ctx context.Context) error {
	// The host publishes UDP only on this specific interface. The address belongs
	// to the host, not the isolated network namespace inside the container.
	if _, err := bindAddress(os.Getenv("COLLECTOR_HOST_IP")); err != nil {
		return err
	}
	host, password := os.Getenv("NATS_HOST"), os.Getenv("NATS_COLLECTOR_PASSWORD")
	if host == "" || password == "" {
		return errors.New("missing collector broker configuration")
	}
	interfaces, err := net.Interfaces()
	if err != nil {
		return errors.New("cannot enumerate interfaces")
	}
	var links []link
	var local []netip.Prefix
	for _, iface := range interfaces {
		addresses, err := iface.Addrs()
		if err != nil {
			return errors.New("cannot verify local interfaces")
		}
		for _, a := range addresses {
			if p, err := netip.ParsePrefix(a.String()); err == nil && p.Addr().Is4() && !p.Addr().IsLoopback() {
				links = append(links, link{iface.Name, p})
				local = append(local, p)
			}
		}
	}
	vpn := os.Getenv("TOD_COLLECTOR_VPN") == "1"
	if !isolated(links, vpn) {
		return errors.New("missing isolated collector network")
	}
	nc, err := nats.Connect("nats://"+net.JoinHostPort(host, "4222"), nats.UserInfo("collector", password),
		nats.CustomInboxPrefix("_TOD.main"), nats.MaxReconnects(-1), nats.ReconnectBufSize(-1),
		nats.Timeout(3*time.Second), nats.ErrorHandler(func(_ *nats.Conn, _ *nats.Subscription, _ error) { slog.Warn("Collector broker operation failed") }))
	if err != nil {
		return errors.New("collector broker unavailable")
	}
	defer nc.Close()
	var sockets []*collect.Socket
	for _, network := range links {
		device := ""
		if vpn {
			device = network.name
		}
		for listener, port := range map[string]uint16{"syslog": 5514, "trap": 5162, "netflow": 2055, "sflow": 6343} {
			addr := netip.AddrPortFrom(network.prefix.Addr(), port)
			s, err := collect.Listen(ctx, addr, listener, device)
			if err != nil {
				return errors.New("collector listener unavailable")
			}
			defer s.Conn.Close()
			sockets = append(sockets, s)
		}
	}
	// Unknown protocols fail closed until their decoders are installed.
	in := collect.NewIngress(collect.NewControl(time.Now()), collect.DecodeEvent)
	in.Flows = collect.NewFlows()
	return in.Run(ctx, nc, sockets, func(ip netip.Addr) bool { return hidden(ip, local) })
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	err := run(ctx)
	stop()
	if err != nil {
		slog.Error("Collector stopped", "reason", err)
		os.Exit(1)
	}
}
