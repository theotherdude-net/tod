package collect

import (
	"bufio"
	"context"
	"encoding/hex"
	"encoding/json"
	"net"
	"net/netip"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/google/uuid"
)

func TestIngressVerificationBeforeDecode(t *testing.T) {
	now, rows := fixture(t)
	b := rows[0]
	b.Path, b.Listener = "local", "syslog"
	c := NewControl(now)
	s, err := NewSources("main", now, now.Add(time.Minute), []Binding{b})
	if err != nil {
		t.Fatal(err)
	}
	c.Limit.Assign(s)
	c.Sources.Store(s)
	calls := 0
	in := NewIngress(c, func(source string, data []byte, _ time.Time) (json.RawMessage, string) {
		calls++
		if string(data) != "fixture" || source != "syslog" {
			t.Fatal("unexpected input")
		}
		return json.RawMessage(`{"message":"test source"}`), ""
	})
	p := Packet{Data: []byte("fixture"), ID: uuid.New(), Address: b.Address, ReceivedAt: now, Path: Path{Kind: "local", Collector: "main", Protocol: "syslog", Listener: "syslog", Verified: true}}
	for _, bad := range []string{"unknown", "hidden", "unverified", "late", "before"} {
		badPacket := p
		at := now
		switch bad {
		case "unknown":
			badPacket.Address = netip.MustParseAddr("203.0.113.222")
		case "hidden":
			badPacket.Path.Hidden = true
		case "unverified":
			badPacket.Path.Verified = false
		case "late":
			at = now.Add(time.Minute)
		case "before":
			badPacket.ReceivedAt = now.Add(-time.Second)
		}
		in.handle(badPacket, at)
	}
	if calls != 0 {
		t.Fatal("parsed unassigned data")
	}
	in.handle(p, now)
	part := in.Out.next(now, true)
	if calls != 1 || part == nil || part.first.ID != p.ID.String() || part.first.TenantID != b.TenantID.String() || part.first.Match != "bound" || part.first.BindingID != b.ID.String() {
		t.Fatal("lost receipt or binding")
	}
}

func TestReaderOversizeAndHidden(t *testing.T) {
	c := NewControl(time.Now())
	in := NewIngress(c, nil)
	conn, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	done := make(chan error, 1)
	addr := conn.LocalAddr().(*net.UDPAddr)
	go func() {
		done <- in.Read(&Socket{Conn: conn, Listener: "syslog"}, func(ip netip.Addr) bool { return ip.IsLoopback() })
	}()
	for _, data := range [][]byte{make([]byte, MaxDatagram+10), []byte("fixture")} {
		if _, err = conn.WriteToUDP(data, addr); err != nil {
			t.Fatal(err)
		}
	}
	ctx, cancel := context.WithTimeout(t.Context(), time.Second)
	defer cancel()
	p := in.Queue.Take(ctx)
	if string(p.Data) != "fixture" || !p.Path.Hidden || p.ID == uuid.Nil || p.ReceivedAt.IsZero() {
		t.Fatal("wrong datagram")
	}
	if err = conn.Close(); err != nil {
		t.Fatal(err)
	}
	if err = <-done; err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(c.Health.Frame()), `"reason":"oversize"`) {
		t.Fatal("oversized datagram not counted")
	}
}

func TestSocketDropAccounting(t *testing.T) {
	r := strings.NewReader("sl local_address rem_address st tx_queue rx_queue tr tm->when retrnsmt uid timeout inode ref pointer drops\n 1: 00000000:158A 00000000:0000 07 0000:0000 00:0000 0000 65534 0 2345 2 0 9\n 2: 00000000:158A 00000000:0000 07 0000:0000 00:0000 0000 65534 0 2346 2 0 10\n")
	counts, err := socketDrops(r, []*Socket{{inode: 2345}})
	if err != nil || counts[2345] != 9 || len(counts) != 1 {
		t.Fatal(counts)
	}
}

func TestTunnelAdmission(t *testing.T) {
	now, rows := fixture(t)
	b := rows[1]
	b.Listener = "syslog"
	c := NewControl(now)
	calls := 0
	in := NewIngress(c, func(_ string, _ []byte, _ time.Time) (json.RawMessage, string) {
		calls++
		return json.RawMessage("{}"), ""
	})
	assign := func(active ...Binding) {
		s, err := NewSources("main", now, now.Add(time.Minute), active)
		if err != nil {
			t.Fatal(err)
		}
		c.Limit.Assign(s)
		c.Sources.Store(s)
	}
	assign(b)
	local := &Socket{Listener: "syslog"}
	vpn := &Socket{Listener: "syslog", vpn: true}
	packet := func(sock *Socket, hidden bool) Packet {
		return Packet{Data: []byte("fixture"), ID: uuid.New(), ReceivedAt: now, Address: b.Address,
			Path: sock.path(b.Address, hidden, c.Sources.Load())}
	}
	in.handle(packet(local, false), now)
	in.handle(packet(vpn, true), now)
	in.handle(packet(vpn, false), now.Add(time.Minute))
	queued := packet(vpn, false)
	assign()
	in.handle(queued, now)
	in.handle(packet(vpn, false), now)
	other := b
	other.ID, other.TenantID = uuid.New(), uuid.New()
	assign(b, other)
	in.handle(packet(vpn, false), now)
	assign(other)
	in.handle(queued, now)
	if calls != 0 {
		t.Fatal("decoded local, hidden, expired, revoked, ambiguous or reassigned packet")
	}
	assign(b)
	in.handle(packet(vpn, false), now)
	part := in.Out.next(now, true)
	if calls != 1 || part == nil || part.first.Match != "vpn" || part.first.BindingID != b.ID.String() || part.first.TenantID != b.TenantID.String() {
		t.Fatal("lost authenticated assignment")
	}
}

// newIngress returns an ingress in which the two senders do not share a line.
// Lines are picked by a hash that differs for each process, so one time in 64 they would.
func newIngress(t *testing.T, c *Control, a, b Binding, decode Decode) *Ingress {
	t.Helper()
	of := func(in *Ingress, b Binding) *line {
		return in.line(Packet{Address: b.Address, Path: (&Socket{Listener: b.Listener}).path(b.Address, false, nil)})
	}
	for range 100 {
		if in := NewIngress(c, decode); of(in, a) != of(in, b) {
			return in
		}
	}
	t.Fatal("every seed put the two senders in one line")
	return nil
}

// workOff runs the collector's workers until everything queued has been handled.
// The wait only turns a hang into a failure.
func workOff(t *testing.T, in *Ingress, workers int, at time.Time) {
	t.Helper()
	ctx, stop := context.WithCancel(context.Background())
	var group sync.WaitGroup
	for range workers {
		group.Go(func() { in.work(ctx, func() time.Time { return at }) })
	}
	for wait := time.Now(); len(in.Queue.packets) > 0 && time.Since(wait) < time.Minute; {
		time.Sleep(50 * time.Microsecond)
	}
	stop()
	group.Wait()
	if left := len(in.Queue.packets); left != 0 {
		t.Fatalf("%d datagrams were never handled", left)
	}
}

// A router's export, captured without a gap and queued in the order it came,
// is decoded in that order by the four workers: no record is reported lost and
// no data arrives before its template.
func TestOneExportersDatagramsAreDecodedInTheOrderReceived(t *testing.T) {
	file, err := os.Open("testdata/flow/chr-7.25.3-ipfix.jsonl")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	var datagrams [][]byte
	lines := bufio.NewScanner(file)
	lines.Buffer(make([]byte, 1<<20), 1<<20)
	for lines.Scan() {
		var row struct{ Hex string }
		if err := json.Unmarshal(lines.Bytes(), &row); err != nil {
			t.Fatal(err)
		}
		b, err := hex.DecodeString(row.Hex)
		if err != nil {
			t.Fatal(err)
		}
		datagrams = append(datagrams, b)
	}
	if len(datagrams) < 50 {
		t.Fatalf("%d datagrams in the capture", len(datagrams))
	}
	const trials = 200
	bad, lost, waiting := 0, uint64(0), 0
	for range trials {
		in, rows, _ := flowIngress(t)
		sock := &Socket{Listener: "netflow"}
		for _, data := range datagrams {
			if why := in.Queue.Offer(Packet{Data: data, ID: uuid.New(), ReceivedAt: exported, Address: rows[0].Address,
				Path: sock.path(rows[0].Address, false, in.control.Sources.Load())}); why != "" {
				t.Fatal(why)
			}
		}
		workOff(t, in, 4, exported)
		decoded := 0
		for _, m := range wire(t, in.Flows.Messages(exported.Add(time.Second))) {
			if e := m.Exporter; e != nil {
				decoded += int(e.Datagrams)
				lost, waiting = lost+e.Flows, waiting+e.Awaiting
				if e.Flows > 0 || e.Awaiting > 0 {
					bad++
				}
			}
		}
		if decoded != len(datagrams) {
			t.Fatalf("%d of %d datagrams decoded", decoded, len(datagrams))
		}
	}
	if bad != 0 {
		t.Errorf("%d of %d trials reported loss that did not happen: %d records missing, %d sets before their template", bad, trials, lost, waiting)
	}
}

// Syslog and traps too: each sender's datagrams are handled in the order they
// came, whichever listener they came to, and senders do not wait for each other.
func TestEachSendersDatagramsAreHandledInOrderAndSendersInParallel(t *testing.T) {
	now, rows := fixture(t)
	for i := range rows {
		rows[i].Path, rows[i].Listener = "local", "syslog"
	}
	rows[1].Address = ip("192.0.2.77")
	trap := rows[1]
	trap.ID, trap.Listener, trap.Protocol = uuid.New(), "trap", "trap"
	rows = append(rows, trap)
	c := NewControl(now)
	s, err := NewSources("main", now, now.Add(time.Minute), rows)
	if err != nil {
		t.Fatal(err)
	}
	c.Limit.Assign(s)
	c.Sources.Store(s)
	var mu sync.Mutex
	seen := map[string][]int{}
	held, release := make(chan struct{}), make(chan struct{})
	in := newIngress(t, c, rows[0], rows[1], func(source string, data []byte, _ time.Time) (json.RawMessage, string) {
		name, number, _ := strings.Cut(string(data), " ")
		n, _ := strconv.Atoi(number)
		if name == "slow" && n == 0 {
			close(held)
			<-release
		}
		mu.Lock()
		seen[name] = append(seen[name], n)
		mu.Unlock()
		return json.RawMessage(`{}`), ""
	})
	at := now
	offer := func(b Binding, name string, n int) {
		sock := &Socket{Listener: b.Listener}
		if why := in.Queue.Offer(Packet{Data: []byte(name + " " + strconv.Itoa(n)), ID: uuid.New(), ReceivedAt: at, Address: b.Address,
			Path: sock.path(b.Address, false, s)}); why != "" {
			t.Fatal(why)
		}
	}
	// Order, many times over: three senders mixed together, 100 datagrams each, a second apart to stay inside the rate limits.
	for range 40 {
		clear(seen)
		at = at.Add(time.Second)
		for n := 1; n <= 100; n++ {
			offer(rows[0], "first", n)
			offer(rows[1], "second", n)
			offer(rows[2], "trap", n)
		}
		workOff(t, in, 4, at)
		for name, got := range seen {
			if len(got) != 100 || !slices.IsSorted(got) {
				t.Fatalf("%s: %d handled, in order %v: %v", name, len(got), slices.IsSorted(got), got)
			}
		}
		if len(seen) != 3 {
			t.Fatalf("%d senders handled", len(seen))
		}
	}
	// In parallel: one sender's datagram is stuck in decoding. Its own next ones wait, the other sender's do not.
	clear(seen)
	at = at.Add(time.Second)
	offer(rows[0], "slow", 0)
	for n := 1; n <= 20; n++ {
		offer(rows[0], "slow", n)
		offer(rows[1], "second", n)
	}
	ctx, stop := context.WithCancel(context.Background())
	var group sync.WaitGroup
	for range 4 {
		group.Go(func() { in.work(ctx, func() time.Time { return at }) })
	}
	<-held
	for wait := time.Now(); time.Since(wait) < 10*time.Second; time.Sleep(time.Millisecond) {
		mu.Lock()
		done := len(seen["second"]) == 20
		mu.Unlock()
		if done {
			break
		}
	}
	mu.Lock()
	if len(seen["second"]) != 20 || len(seen["slow"]) != 0 {
		t.Errorf("while one sender was held: %d of the other's handled, %d of its own", len(seen["second"]), len(seen["slow"]))
	}
	mu.Unlock()
	close(release)
	for wait := time.Now(); len(in.Queue.packets) > 0 && time.Since(wait) < time.Minute; {
		time.Sleep(time.Millisecond)
	}
	stop()
	group.Wait()
	if got := seen["slow"]; len(got) != 21 || !slices.IsSorted(got) {
		t.Errorf("the held sender: %v", got)
	}
}

// What waits behind a slow sender is still inside the queue's limit: the
// workers cannot move it somewhere uncounted. When the limit is reached the
// refusal is overload, as before, and room returns as datagrams are handled.
func TestDatagramsWaitingForTheirSenderCountAgainstTheQueue(t *testing.T) {
	now, rows := fixture(t)
	b := rows[0]
	b.Path, b.Listener = "local", "syslog"
	c := NewControl(now)
	s, err := NewSources("main", now, now.Add(time.Minute), []Binding{b})
	if err != nil {
		t.Fatal(err)
	}
	c.Limit.Assign(s)
	c.Sources.Store(s)
	held, release := make(chan struct{}), make(chan struct{})
	handled := 0
	in := NewIngress(c, func(string, []byte, time.Time) (json.RawMessage, string) {
		if handled++; handled == 1 {
			close(held)
			<-release
		}
		return json.RawMessage(`{}`), ""
	})
	p := Packet{Data: []byte("one"), ReceivedAt: now, Address: b.Address, Path: (&Socket{Listener: "syslog"}).path(b.Address, false, s)}
	ctx, stop := context.WithCancel(context.Background())
	var group sync.WaitGroup
	for range 4 {
		group.Go(func() { in.work(ctx, func() time.Time { return now }) })
	}
	if why := in.Queue.Offer(p); why != "" {
		t.Fatal(why)
	}
	<-held
	taken, refused := 1, 0
	for range 2 * maxQueued {
		switch why := in.Queue.Offer(p); why {
		case "":
			taken++
		case "overload":
			refused++
		default:
			t.Fatal(why)
		}
	}
	if taken != maxQueued || refused != maxQueued+1 {
		t.Errorf("%d taken with one sender held, the limit is %d; %d refused", taken, maxQueued, refused)
	}
	close(release)
	for wait := time.Now(); time.Since(wait) < time.Minute; time.Sleep(time.Millisecond) {
		in.Queue.mu.Lock()
		left := in.Queue.count
		in.Queue.mu.Unlock()
		if left == 0 {
			break
		}
	}
	stop()
	group.Wait()
	// Everything taken was handled or counted: the organization's 1,000 in one second, the rest refused for the rate.
	limited := c.Health.drops[dropKey{b.ID.String(), b.Revision, "syslog", "rate_limit"}]
	if in.Queue.count != 0 || in.Queue.bytes != 0 || handled != 1000 || limited != int64(maxQueued-1000) || in.Queue.Offer(p) != "" {
		t.Errorf("%d and %d bytes left in the queue, %d handled, %d over the rate", in.Queue.count, in.Queue.bytes, handled, limited)
	}
}

// A datagram with nothing in it, from every place that queues one, is handled
// and leaves the queue like any other. The queue does not tell an empty
// datagram from "nothing taken" by looking at its payload.
func TestEmptyDatagramsLeaveTheQueue(t *testing.T) {
	in, b, now, _ := rawFixture(t)
	held := func() (int, int) {
		in.Queue.mu.Lock()
		defer in.Queue.mu.Unlock()
		return in.Queue.count, in.Queue.bytes
	}
	// Offered directly, with no payload and with an empty one.
	for _, data := range [][]byte{nil, {}} {
		if why := in.Queue.Offer(Packet{Data: data, ID: uuid.New(), ReceivedAt: now, Address: b.Address}); why != "" {
			t.Fatal(why)
		}
	}
	// From a socket: an empty UDP datagram, then one with a byte in it.
	conn, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	read := make(chan error, 1)
	go func() { read <- in.Read(&Socket{Conn: conn, Listener: "syslog"}, nil) }()
	for _, data := range [][]byte{{}, []byte("x")} {
		if _, err = conn.WriteToUDP(data, conn.LocalAddr().(*net.UDPAddr)); err != nil {
			t.Fatal(err)
		}
	}
	for wait := time.Now(); time.Since(wait) < 10*time.Second; time.Sleep(time.Millisecond) {
		if n, _ := held(); n == 4 {
			break
		}
	}
	// From an agent: records without data are refused before the queue, the one with data is queued.
	subject, data := rawMessage(b, now, func(m map[string]any) {
		m["records"] = []rawRecord{{uuid.NewString(), now, nil}, {uuid.NewString(), now, []byte{}}, {uuid.NewString(), now, []byte("<13>third")}}
	})
	if n := in.Raw(subject, data); n != 1 {
		t.Fatalf("%d agent records queued", n)
	}
	if n, bytes := held(); n != 5 || bytes != 1+len("<13>third") {
		t.Fatalf("%d datagrams and %d bytes queued", n, bytes)
	}
	workOff(t, in, 4, now)
	if n, bytes := held(); n != 0 || bytes != 0 {
		t.Fatalf("%d datagrams and %d bytes never left the queue", n, bytes)
	}
	// All of the queue is there to be filled again.
	full := make([]byte, MaxDatagram)
	for i := range maxQueuedBytes / MaxDatagram {
		if why := in.Queue.Offer(Packet{Data: full}); why != "" {
			t.Fatalf("datagram %d: %s", i, why)
		}
	}
	if in.Queue.Offer(Packet{Data: full}) != "overload" {
		t.Error("the queue took more than its limit")
	}
	if err = conn.Close(); err != nil {
		t.Fatal(err)
	}
	if err = <-read; err != nil {
		t.Fatal(err)
	}
}
