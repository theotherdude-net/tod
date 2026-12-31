package collect

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"hash/maphash"
	"io"
	"net"
	"net/netip"
	"os"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/google/uuid"
)

// Decode turns one verified datagram into an event body, or names the reason
// it is dropped. received is the receipt time, which places a device time.
type Decode func(source string, data []byte, received time.Time) (body json.RawMessage, drop string)

// DecodeEvent is the production decoder. A source without a parser is counted
// as invalid and never stored.
func DecodeEvent(source string, data []byte, received time.Time) (json.RawMessage, string) {
	switch source {
	case "syslog":
		// No per-device zone is configured yet, so only times with an offset become instants.
		if body, err := json.Marshal(ParseSyslog(data, received, nil)); err == nil {
			return body, ""
		}
	case "trap":
		trap, err := DecodeTrap(data)
		if errors.Is(err, ErrInform) {
			return nil, "unsupported_inform"
		}
		if err == nil {
			return trap.Body(), ""
		}
	}
	return nil, "invalid"
}

type Ingress struct {
	Queue   *Queue
	Out     *Batcher
	Flows   *Flows // nil until the process enables flow collection
	control *Control
	decode  Decode

	// One sender's datagrams are handled in the order they were queued, or an
	// exporter's sequence would show loss that did not happen and data would
	// be read before its template. A worker puts what it takes in the sender's
	// line while it holds taking, so the line has the queue's order.
	taking sync.Mutex
	lines  [64]line
	seed   maphash.Seed // random for each process, so a sender cannot choose whose line it shares
}

// line holds datagrams that wait for an earlier one from the same sender. One
// worker at a time handles a line. The others leave what they took and go on,
// so a slow sender keeps one worker and the rest are free for everyone else.
// What waits here still counts against the queue's limits.
type line struct {
	mu      sync.Mutex
	waiting []Packet
	busy    bool
}

func NewIngress(c *Control, decode Decode) *Ingress {
	return &Ingress{Queue: NewQueue(), Out: NewBatcher("main", c.Health.Drop), control: c, decode: decode, seed: maphash.MakeSeed()}
}

// line picks where a sender's datagrams wait their turn. Senders that share a
// line are handled one after another, which costs time and nothing else.
func (in *Ingress) line(p Packet) *line {
	type sender struct {
		kind, listener string
		address        netip.Addr
	}
	return &in.lines[maphash.Comparable(in.seed, sender{p.Path.Kind, p.Path.Listener, p.Address})%uint64(len(in.lines))]
}

func protocol(listener string) string {
	if listener == "netflow" || listener == "sflow" {
		return "flow"
	}
	return listener
}

const VPNDevice = "todvpn0"

// Listen pins both paths to their respective devices in dual-link mode.
func Listen(ctx context.Context, addr netip.AddrPort, listener, device string) (*Socket, error) {
	var config net.ListenConfig
	if device != "" {
		config.Control = bindDevice(device)
	}
	conn, err := config.ListenPacket(ctx, "udp4", addr.String())
	if err != nil {
		return nil, err
	}
	sock, err := Track(conn.(*net.UDPConn), listener)
	if err != nil {
		_ = conn.Close()
		return nil, err
	}
	sock.vpn = device == VPNDevice
	return sock, nil
}

func (s *Socket) path(ip netip.Addr, hidden bool, sources *Sources) Path {
	path := Path{Kind: "local", Collector: "main", Listener: s.Listener, Protocol: protocol(s.Listener), Verified: true, Hidden: hidden}
	if s.vpn {
		path.Kind = "vpn"
		// The API grants only assigned peers and reserved aliases. Freeze their
		// identity at receipt. Resolve checks the current grant again after queuing.
		if !hidden && sources != nil {
			b := sources.active[sender{"vpn", s.Listener, path.Protocol, ip}]
			path.TenantID, path.SiteID, path.DeviceID = b.TenantID, b.SiteID, b.DeviceID
		}
	}
	return path
}

// Read owns one restricted socket. An extra byte detects truncation
// without allocating an entire maximum-size UDP datagram.
func (in *Ingress) Read(s *Socket, hidden func(netip.Addr) bool) error {
	var buf [MaxDatagram + 1]byte
	for {
		n, peer, err := s.Conn.ReadFromUDPAddrPort(buf[:])
		if errors.Is(err, net.ErrClosed) {
			return nil
		}
		if err != nil {
			return err
		}
		ip := peer.Addr().Unmap()
		path := s.path(ip, hidden == nil || hidden(ip), in.control.Sources.Load())
		p := Packet{ReceivedAt: time.Now().UTC(), Address: ip, Path: path, Data: buf[:n], ID: uuid.New()}
		in.offer(p)
	}
}

// offer queues a datagram from a socket, or counts why it was not taken.
func (in *Ingress) offer(p Packet) {
	why := in.Queue.Offer(p)
	if why == "" {
		return
	}
	in.control.Health.Drop(Record{Source: p.Path.Protocol}, why, 1)
	if p.Path.Protocol != "flow" || in.Flows == nil {
		return
	}
	// The exporter numbered this datagram. It is told, so the drop is not counted again as lost on the way.
	p.Path.Now = p.ReceivedAt
	if m := Resolve(p.Path, p.Address, in.control.Sources.Load()); m.Reason == "" && m.Binding.Protocol == "flow" {
		in.Flows.Refused(m.Binding, p.Path.Listener, p.Data)
	}
}

func (in *Ingress) Worker(ctx context.Context) { in.work(ctx, time.Now) }

func (in *Ingress) work(ctx context.Context, now func() time.Time) {
	for {
		in.taking.Lock()
		p, ok := in.Queue.take(ctx)
		if !ok {
			in.taking.Unlock()
			return
		}
		l := in.line(p)
		l.mu.Lock()
		l.waiting = append(l.waiting, p)
		mine := !l.busy
		l.busy = true
		l.mu.Unlock()
		in.taking.Unlock()
		// Whoever starts a line finishes it, so nothing taken is left behind when the workers stop.
		for mine {
			l.mu.Lock()
			if len(l.waiting) == 0 {
				l.busy, l.waiting = false, nil
				l.mu.Unlock()
				break
			}
			p, l.waiting[0] = l.waiting[0], Packet{}
			l.waiting = l.waiting[1:]
			l.mu.Unlock()
			in.handle(p, now())
			in.Queue.release(p)
		}
	}
}

func (in *Ingress) handle(p Packet, now time.Time) {
	c := in.control
	s := c.Sources.Load()
	p.Path.Now = now
	m := Resolve(p.Path, p.Address, s)
	agent := p.Path.Kind == "agent"
	// A datagram must arrive under the assignment. An agent record keeps its
	// earlier receipt time, so it must name the exact assignment instead.
	if m.Reason == "" && ((!agent && p.ReceivedAt.Before(s.issued)) ||
		(agent && (m.Binding.ID != p.Binding || m.Binding.Revision != p.Revision))) {
		m.Reason = "stale"
	}
	if m.Reason != "" {
		if agent {
			// The enrollment ID is not a UDP listener and stays out of health.
			c.Health.Drop(Record{Source: p.Path.Protocol}, "invalid", 1)
		} else {
			c.Health.Unmatched(p.Path.Listener, p.Address, m.Reason)
		}
		return
	}
	b := m.Binding
	device := b.DeviceID.String()
	r := Record{ID: p.ID.String(), ReceivedAt: p.ReceivedAt, TenantID: b.TenantID.String(), DeviceID: &device,
		BindingID: b.ID.String(), Revision: b.Revision, Match: m.Method, Source: b.Protocol, SourceAddress: p.Address.String()}
	if b.SiteID != uuid.Nil {
		site := b.SiteID.String()
		r.SiteID = &site
	}
	if !c.Limit.Allow(r.TenantID, device, now) {
		c.Health.Drop(r, "rate_limit", 1)
		if b.Protocol == "flow" && in.Flows != nil {
			in.Flows.Refused(b, p.Path.Listener, p.Data)
		}
		return
	}
	if b.Protocol == "flow" && in.Flows != nil {
		if why := in.Flows.Add(b, p.Path.Listener, p.Data, p.ReceivedAt); why != "" {
			c.Health.Drop(r, why, 1)
		}
		return
	}
	drop := "invalid"
	if in.decode != nil {
		r.Body, drop = in.decode(b.Protocol, p.Data, p.ReceivedAt)
	}
	if drop != "" {
		c.Health.Drop(r, drop, 1)
		return
	}
	in.Out.Add(r)
}

// Socket tracks the kernel socket inode, not the port alone. A different interface
// may listen on the same port. Sample before shutdown while the fd is open.
type Socket struct {
	Conn     *net.UDPConn
	Listener string
	vpn      bool
	inode    uint64
	previous uint32
}

func Track(conn *net.UDPConn, listener string) (*Socket, error) {
	raw, err := conn.SyscallConn()
	if err != nil {
		return nil, err
	}
	var stat syscall.Stat_t
	var statErr error
	if err = raw.Control(func(fd uintptr) { statErr = syscall.Fstat(int(fd), &stat) }); err != nil {
		return nil, err
	}
	if statErr != nil {
		return nil, statErr
	}
	return &Socket{Conn: conn, Listener: listener, inode: stat.Ino}, nil
}

func socketDrops(r io.Reader, sockets []*Socket) (map[uint64]uint32, error) {
	counts := make(map[uint64]uint32)
	scan := bufio.NewScanner(r)
	for scan.Scan() {
		fields := strings.Fields(scan.Text())
		if len(fields) < 13 {
			continue
		}
		inode, e1 := strconv.ParseUint(fields[9], 10, 64)
		drops, e2 := strconv.ParseUint(fields[12], 10, 32)
		if e1 == nil && e2 == nil && inode != 0 {
			for _, s := range sockets {
				if s.inode == inode {
					counts[inode] = uint32(drops)
					break
				}
			}
		}
	}
	return counts, scan.Err()
}

func (h *Health) Sample(sockets []*Socket) error {
	f, err := os.Open("/proc/net/udp")
	if err != nil {
		return err
	}
	defer f.Close()
	counts, err := socketDrops(f, sockets)
	if err != nil {
		return err
	}
	for _, s := range sockets {
		if n, ok := counts[s.inode]; ok {
			if delta := n - s.previous; delta != 0 {
				h.Drop(Record{Source: protocol(s.Listener)}, "socket", int(delta))
				s.previous = n
			}
		}
	}
	return nil
}
