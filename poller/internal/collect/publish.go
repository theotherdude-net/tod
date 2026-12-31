package collect

import (
	"context"
	"encoding/json"
	"sync"
	"time"
)

const (
	batchBytes   = 256 << 10
	batchRecords = 256
	flushDelay   = 250 * time.Millisecond
)

type Record struct {
	ID            string          `json:"id"`
	TenantID      string          `json:"tenant_id"`
	BindingID     string          `json:"binding_id"`
	Revision      int64           `json:"binding_revision"`
	SiteID        *string         `json:"site_id"`
	DeviceID      *string         `json:"device_id"`
	Source        string          `json:"source"`
	SourceAddress string          `json:"source_address"`
	Match         string          `json:"match"`
	Reason        string          `json:"reason,omitempty"`
	ReceivedAt    time.Time       `json:"received_at"`
	Body          json.RawMessage `json:"body"`
}

type group struct {
	tenant, binding string
	revision        int64
}
type batch struct {
	first Record
	data  []byte
	count int
	due   time.Time
}
type outbox struct {
	batches      []*batch
	bytes, count int
}

// Batcher accepts concurrent readers. One publisher removes batches, rotating
// tenants between sends. Never hold the queue lock while waiting for the broker.
type Batcher struct {
	mu           sync.Mutex
	collector    string
	drop         func(Record, string, int)
	open         map[group]*batch
	queues       map[string]*outbox
	order        []string
	bytes, count int
	wake         chan struct{}
	closed       bool
}

func NewBatcher(collector string, drop func(Record, string, int)) *Batcher {
	return &Batcher{collector: collector, drop: drop, open: make(map[group]*batch), queues: make(map[string]*outbox), wake: make(chan struct{}, 1)}
}

func (b *Batcher) Add(r Record) bool { return b.add(r, time.Now()) }

func (b *Batcher) add(r Record, now time.Time) bool {
	encoded, err := json.Marshal(r)
	if err != nil || len(encoded)+2 > batchBytes {
		b.drop(r, "invalid", 1)
		return false
	}
	key := group{r.TenantID, r.BindingID, r.Revision}
	b.mu.Lock()
	if b.closed {
		b.mu.Unlock()
		b.drop(r, "shutdown", 1)
		return false
	}
	q := b.queues[key.tenant]
	if b.count >= maxQueued || b.bytes+len(encoded)+2 > maxQueuedBytes ||
		(q != nil && (q.count >= maxQueued/4 || q.bytes+len(encoded)+2 > maxQueuedBytes/4)) {
		b.mu.Unlock()
		b.drop(r, "overload", 1)
		return false
	}
	if q == nil {
		q = &outbox{}
		b.queues[key.tenant] = q
		b.order = append(b.order, key.tenant)
	}
	part := b.open[key]
	if part != nil && len(part.data)+len(encoded)+1 > batchBytes {
		b.seal(key, part)
		part = nil
	}
	before := 0
	if part == nil {
		r.Body = nil
		part = &batch{first: r, due: now.Add(flushDelay), data: []byte{'['}}
		b.open[key] = part
		q.batches = append(q.batches, part)
	} else {
		before = len(part.data)
		part.data[before-1] = ','
	}
	part.data = append(part.data, encoded...)
	part.data = append(part.data, ']')
	part.count++
	b.count++
	b.bytes += len(part.data) - before
	q.count++
	q.bytes += len(part.data) - before
	if part.count == batchRecords || len(part.data) == batchBytes {
		b.seal(key, part)
	}
	b.mu.Unlock()
	return true
}

func (b *Batcher) seal(key group, p *batch) {
	delete(b.open, key)
	p.due = time.Time{}
	select {
	case b.wake <- struct{}{}:
	default:
	}
}

func (b *Batcher) next(now time.Time, force bool) *batch {
	b.mu.Lock()
	defer b.mu.Unlock()
	for range len(b.order) {
		tenant := b.order[0]
		b.order = b.order[1:]
		q := b.queues[tenant]
		i := 0
		if !force {
			for i < len(q.batches) && now.Before(q.batches[i].due) {
				i++
			}
		}
		if i == len(q.batches) {
			b.order = append(b.order, tenant)
			continue
		}
		part := q.batches[i]
		copy(q.batches[i:], q.batches[i+1:])
		q.batches[len(q.batches)-1] = nil
		q.batches = q.batches[:len(q.batches)-1]
		if len(q.batches) > 0 {
			b.order = append(b.order, tenant)
		} else {
			delete(b.queues, tenant)
		}
		key := group{tenant, part.first.BindingID, part.first.Revision}
		if b.open[key] == part {
			delete(b.open, key)
		}
		q.count -= part.count
		q.bytes -= len(part.data)
		b.bytes -= len(part.data)
		b.count -= part.count
		return part
	}
	return nil
}

type Publish func(context.Context, string, []byte) error

// Run owns publication and closes admission before a bounded final drain.
func (b *Batcher) Run(ctx context.Context, limit *Limiter, send Publish) {
	ticker := time.NewTicker(flushDelay)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			b.mu.Lock()
			b.closed = true
			b.mu.Unlock()
			drain, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
			b.flush(drain, time.Now(), true, limit, send)
			cancel()
			return
		case <-ticker.C:
			b.flush(ctx, time.Now().Add(flushDelay), false, limit, send)
		case <-b.wake:
			b.flush(ctx, time.Now(), false, limit, send)
		}
	}
}

func (b *Batcher) flush(ctx context.Context, now time.Time, force bool, limit *Limiter, send Publish) {
	for part := b.next(now, force); part != nil; part = b.next(now, force) {
		r := part.first
		if ctx.Err() == nil && !limit.AllowBytes(r.TenantID, len(part.data), time.Now()) {
			b.drop(r, "byte_limit", part.count)
			continue
		}
		subject := "telemetry.events." + b.collector + "." + r.TenantID + "." + r.BindingID
		if reason := deliver(ctx, send, subject, part.data); reason != "" {
			b.drop(r, reason, part.count)
		}
	}
}

// deliver tries three times. It returns "" once the broker has the message.
func deliver(ctx context.Context, send Publish, subject string, data []byte) string {
	for range 3 {
		if ctx.Err() != nil {
			break
		}
		attempt, cancel := context.WithTimeout(ctx, 5*time.Second)
		err := send(attempt, subject, data)
		cancel()
		if err == nil {
			return ""
		}
	}
	if ctx.Err() != nil {
		return "shutdown"
	}
	return "publish_failed"
}
