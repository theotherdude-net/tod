package collect

import (
	"context"
	"net/netip"
	"sync"
	"time"

	"github.com/google/uuid"
)

const (
	MaxDatagram    = 8192
	maxQueued      = 8192
	maxQueuedBytes = 16 << 20
	tenantBytes    = 1 << 20
	refill         = time.Second / 200
	deviceBurst    = 2000 * refill
)

type Packet struct {
	Data       []byte
	ID         uuid.UUID
	ReceivedAt time.Time
	Path       Path
	Address    netip.Addr
	// Set only for agent records: the assignment the API attributed them to.
	Binding  uuid.UUID
	Revision int64
}

// Queue bounds what is held between receipt and handling: what is still in
// packets and what a worker has taken and not yet handled.
type Queue struct {
	packets chan Packet
	mu      sync.Mutex
	count   int
	bytes   int
}

func NewQueue() *Queue { return &Queue{packets: make(chan Packet, maxQueued)} }

// Offer copies the reader's scratch buffer only after reserving capacity.
// Before resolution the caller can count loss against the listener alone.
func (q *Queue) Offer(p Packet) string {
	if len(p.Data) > MaxDatagram {
		return "oversize"
	}
	q.mu.Lock()
	defer q.mu.Unlock()
	if q.count == cap(q.packets) || q.bytes+len(p.Data) > maxQueuedBytes {
		return "overload"
	}
	q.count++
	q.bytes += len(p.Data)
	data := make([]byte, len(p.Data))
	copy(data, p.Data)
	p.Data = data
	q.packets <- p
	return ""
}

// Take returns a nil payload when the worker is cancelled.
func (q *Queue) Take(ctx context.Context) Packet {
	p, ok := q.take(ctx)
	if ok {
		q.release(p)
	}
	return p
}

// take leaves the packet counted until release, for a worker that may hold it
// for a while. It says whether it took one: a packet's payload does not.
func (q *Queue) take(ctx context.Context) (Packet, bool) {
	select {
	case <-ctx.Done():
		return Packet{}, false
	case p, ok := <-q.packets:
		return p, ok
	}
}

func (q *Queue) release(p Packet) {
	q.mu.Lock()
	q.count--
	q.bytes -= len(p.Data)
	q.mu.Unlock()
}

type bucket struct {
	last   time.Time
	credit time.Duration
}

type quota struct {
	second       int64
	count, bytes int
	devices      map[string]*bucket
}

type Limiter struct {
	mu      sync.Mutex
	tenants map[string]*quota
}

// Assign limits state to verified active devices. Keep accumulated usage on refresh.
func (l *Limiter) Assign(s *Sources) {
	l.mu.Lock()
	defer l.mu.Unlock()
	next := make(map[string]*quota)
	for _, b := range s.active {
		if b.ID == uuid.Nil {
			continue
		}
		tenant, device := b.TenantID.String(), b.DeviceID.String()
		old := l.tenants[tenant]
		q := next[tenant]
		if q == nil {
			q = &quota{devices: make(map[string]*bucket)}
			if old != nil {
				q.second, q.count, q.bytes = old.second, old.count, old.bytes
			}
			next[tenant] = q
		}
		if old != nil && old.devices[device] != nil {
			q.devices[device] = old.devices[device]
		} else {
			q.devices[device] = &bucket{credit: deviceBurst}
		}
	}
	l.tenants = next
}

func (q *quota) advance(now time.Time) {
	if now.Unix() > q.second {
		q.second, q.count, q.bytes = now.Unix(), 0, 0
	}
}

func (l *Limiter) Allow(tenant, source string, now time.Time) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	q := l.tenants[tenant]
	if q == nil {
		return false
	}
	d := q.devices[source]
	if d == nil {
		return false
	}
	q.advance(now)
	if q.count >= 1000 {
		return false
	}
	if now.After(d.last) {
		d.credit = min(deviceBurst, d.credit+min(now.Sub(d.last), deviceBurst))
		d.last = now
	}
	if d.credit < refill {
		return false
	}
	d.credit -= refill
	q.count++
	return true
}

func (l *Limiter) AllowBytes(tenant string, n int, now time.Time) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	q := l.tenants[tenant]
	if q == nil {
		return false
	}
	q.advance(now)
	if n <= 0 || n > tenantBytes-q.bytes {
		return false
	}
	q.bytes += n
	return true
}
