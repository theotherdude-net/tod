package synthetic

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/binary"
	"errors"
	"net"
	"net/netip"
	"time"

	"golang.org/x/net/icmp"
	"golang.org/x/net/ipv4"
	"golang.org/x/net/ipv6"
)

const pingCount = 5

// ping sends five echo requests through an unprivileged echo socket and counts the
// replies. It never opens a raw socket. Where the socket is not available the check is
// unsupported, which says nothing about the target.
func (p *probe) ping() Result {
	addrs, stop := p.addresses(p.check.Target)
	if stop != nil {
		return *stop
	}
	to := addrs[0]
	conn, err := p.net.Ping(p.ctx, to)
	if err != nil {
		var refused *Refused
		if errors.As(err, &refused) {
			return failed(StateError, refused.Reason)
		}
		return unsupported("The server may not open a ping socket. Its administrator can allow unprivileged ping for the poller.")
	}
	defer func() { _ = conn.Close() }()
	// A read cannot outlive the run.
	defer context.AfterFunc(p.ctx, func() { _ = conn.Close() })()

	var id [2]byte
	var token [8]byte
	if _, err = rand.Read(id[:]); err != nil {
		return failed(StateError, "The server could not prepare the packets.")
	}
	if _, err = rand.Read(token[:]); err != nil {
		return failed(StateError, "The server could not prepare the packets.")
	}
	deadline, _ := p.ctx.Deadline()
	gap := min(200*time.Millisecond, time.Until(deadline)/(pingCount+1))
	var sentAt [pingCount]time.Time
	var rtt [pingCount]time.Duration
	var got [pingCount]bool
	sent, received := 0, 0
	buf := make([]byte, maxEchoReply)
	target := &net.UDPAddr{IP: to.AsSlice()}

	collect := func(until time.Time, last bool) {
		for (!last || received < sent) && p.ctx.Err() == nil {
			_ = conn.SetReadDeadline(until)
			n, from, err := conn.ReadFrom(buf)
			if err != nil {
				return
			}
			now := time.Now()
			seq, ours := echoReply(buf[:n], to.Is4(), token[:])
			if !ours || !sameHost(from, to) {
				continue
			}
			if seq >= sent || got[seq] {
				continue
			}
			got[seq], rtt[seq] = true, now.Sub(sentAt[seq])
			received++
		}
	}

	for seq := 0; seq < pingCount && p.ctx.Err() == nil; seq++ {
		packet, err := echoRequest(to.Is4(), int(binary.BigEndian.Uint16(id[:])), seq, token[:])
		if err != nil {
			return failed(StateError, "The server could not prepare the packets.")
		}
		sentAt[seq] = time.Now()
		if _, err = conn.WriteTo(packet, target); err != nil {
			return connectFailure(err).with(map[string]any{"sent": sent})
		}
		sent++
		if seq < pingCount-1 {
			collect(sentAt[seq].Add(gap), false)
		}
	}
	collect(deadline, true)

	loss := float64(sent-received) / float64(sent) * 100
	r := Result{State: StateOK, LossPct: &loss, Detail: map[string]any{
		"address": to.String(), "sent": sent, "received": received,
	}}
	if received == 0 {
		r.State, r.Detail["reason"] = StateFail, "No reply to the ping packets."
		return r
	}
	var sum, lowest, highest time.Duration
	for seq, ok := range got {
		if !ok {
			continue
		}
		sum += rtt[seq]
		if lowest == 0 || rtt[seq] < lowest {
			lowest = rtt[seq]
		}
		highest = max(highest, rtt[seq])
	}
	r.LatencyMS = msPtr(sum / time.Duration(received))
	r.Detail["min_ms"], r.Detail["max_ms"] = ms(lowest), ms(highest)
	return r
}

func sameHost(from net.Addr, want netip.Addr) bool {
	var ip net.IP
	switch a := from.(type) {
	case *net.UDPAddr:
		ip = a.IP
	case *net.IPAddr:
		ip = a.IP
	}
	got, ok := netip.AddrFromSlice(ip)
	return ok && got.Unmap() == want
}

// maxEchoReply is the most that is read of one incoming message.
const maxEchoReply = 1500

// echoRequest is one echo request as it goes on the wire. The system fills in the IPv6
// checksum, and on Linux it replaces the identifier with the socket's own.
func echoRequest(v4 bool, id, seq int, token []byte) ([]byte, error) {
	var kind icmp.Type = ipv6.ICMPTypeEchoRequest
	if v4 {
		kind = ipv4.ICMPTypeEcho
	}
	msg := icmp.Message{Type: kind, Body: &icmp.Echo{ID: id, Seq: seq, Data: token}}
	return msg.Marshal(nil)
}

// echoReply reports whether msg is an echo reply that carries token, and its sequence
// number. Anything else that arrives on the socket is somebody else's or is not a reply.
func echoReply(msg []byte, v4 bool, token []byte) (seq int, ours bool) {
	proto, kind := 58, icmp.Type(ipv6.ICMPTypeEchoReply) // IPv6-ICMP
	if v4 {
		proto, kind = 1, ipv4.ICMPTypeEchoReply // ICMP
	}
	if len(msg) > maxEchoReply {
		return 0, false
	}
	parsed, err := icmp.ParseMessage(proto, msg)
	if err != nil || parsed.Type != kind {
		return 0, false
	}
	echo, ok := parsed.Body.(*icmp.Echo)
	if !ok || !bytes.Equal(echo.Data, token) {
		return 0, false
	}
	return echo.Seq, true
}

// openPing opens a datagram echo socket, the kind an unprivileged process may hold when
// the system allows it (on Linux, net.ipv4.ping_group_range). It is not a raw socket and
// needs no capability. The error says the system refused.
func openPing(v4 bool) (net.PacketConn, error) {
	if v4 {
		return icmp.ListenPacket("udp4", "0.0.0.0")
	}
	return icmp.ListenPacket("udp6", "::")
}
