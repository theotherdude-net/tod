package collect

import (
	"encoding/json"
	"math"
	"net/netip"
	"sync"
	"time"

	"github.com/google/uuid"
)

type dropKey struct {
	Binding  string `json:"binding_id,omitempty"`
	Revision int64  `json:"revision,omitempty"`
	Source   string `json:"source"`
	Reason   string `json:"reason"`
}

type unknownKey struct {
	Address  netip.Addr `json:"address"`
	Listener string     `json:"listener"`
	Reason   string     `json:"reason"`
}

type dropCount struct {
	dropKey
	Count int64 `json:"count"`
}
type unknownCount struct {
	unknownKey
	Count int64 `json:"count"`
}

// Health holds one immutable frame for retry and one bounded set of deltas. No event
// bodies, router names, tenant IDs or arbitrary strings enter the report.
type Health struct {
	mu        sync.Mutex
	boot      uuid.UUID
	started   time.Time
	seq       int64
	pending   []byte
	confirmed chan struct{}
	drops     map[dropKey]int64
	unmatched map[unknownKey]int64
}

func (h *Health) Drop(r Record, reason string, count int) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.add(dropKey{r.BindingID, r.Revision, r.Source, reason}, int64(count))
}

func (h *Health) add(k dropKey, n int64) {
	// Reserve three overflow bins so an address flood cannot lose the total.
	if len(h.drops) >= 253 && h.drops[k] == 0 {
		k = dropKey{Source: k.Source, Reason: "overflow"}
	}
	h.drops[k] += n
}

func (h *Health) Unmatched(listener string, addr netip.Addr, reason string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	k := unknownKey{addr.Unmap().WithZone(""), listener, reason}
	if len(h.unmatched) >= 256 && h.unmatched[k] == 0 {
		source := listener
		if source == "netflow" || source == "sflow" {
			source = "flow"
		}
		h.add(dropKey{Source: source, Reason: "overflow"}, 1)
		return
	}
	h.unmatched[k]++
}

// Keep excess in the next interval if a long outage exceeds PostgreSQL int4.
func takeCount[K comparable](m map[K]int64, k K) int64 {
	n := min(m[k], math.MaxInt32)
	m[k] -= n
	if m[k] == 0 {
		delete(m, k)
	}
	return n
}

func (h *Health) Frame() []byte {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.pending != nil {
		return h.pending
	}
	h.seq++
	h.confirmed = make(chan struct{})
	drops := make([]dropCount, 0, len(h.drops))
	for k := range h.drops {
		drops = append(drops, dropCount{k, takeCount(h.drops, k)})
	}
	unmatched := make([]unknownCount, 0, len(h.unmatched))
	for k := range h.unmatched {
		unmatched = append(unmatched, unknownCount{k, takeCount(h.unmatched, k)})
	}
	h.pending, _ = json.Marshal(struct {
		Boot      uuid.UUID      `json:"boot_id"`
		Started   time.Time      `json:"started"`
		Seq       int64          `json:"seq"`
		Drops     []dropCount    `json:"drops"`
		Unmatched []unknownCount `json:"unmatched"`
	}{h.boot, h.started, h.seq, drops, unmatched})
	return h.pending
}

func (h *Health) ack(boot uuid.UUID, seq int64) bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.pending == nil || boot != h.boot || seq != h.seq {
		return false
	}
	h.pending = nil
	close(h.confirmed)
	return true
}
