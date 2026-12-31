package collect

import (
	"cmp"
	"maps"
	"math"
	"math/bits"
	"net/netip"
	"slices"
	"sync"
	"sync/atomic"
	"time"
)

const (
	flowTop    = 1000             // keys kept per exporter and minute
	flowKeys   = 200_000          // keys held by the whole process
	flowShare  = 20_000           // keys held for one exporter, so one cannot take the table from the rest
	flowSpan   = 60 * time.Minute // the most of one flow that is placed
	flowSettle = 90 * time.Second // wait after a minute ends before it is emitted
	flowEarly  = 2 * time.Minute  // a flow that ends later than this after receipt has a bad clock
	flowLate   = 2 * time.Hour    // so does one that ended longer ago than this
	flowWindow = int((flowLate+flowSpan+flowEarly)/time.Minute) + 1
)

// FlowOwner is the exporter a flow came from. Exporters are never added together.
type FlowOwner struct {
	TenantID, SiteID, DeviceID, BindingID string
	Revision                              int64
}

// FlowRow is one key's traffic in one minute. The row without addresses is
// everything that did not fit: the keys below the top thousand and those over the limit.
type FlowRow struct {
	InIf, OutIf    uint32
	Src, Dst       netip.Addr
	Proto          uint8
	ServicePort    uint16
	App, AppSource string
	Bytes, Packets uint64
	Estimated      *uint64 // bytes scaled by the sampling rate. Nil when any flow in the row had no rate.
	TimeEstimated  bool    // the exporter's clock was unusable, so the flow was placed to end at receipt
}

type FlowBatch struct {
	Owner      FlowOwner
	Minute     time.Time
	Rows       []FlowRow
	Overflowed uint64 // flows that went straight to the row without addresses because the key limit was reached
}

type flowKey struct {
	in, out   uint32
	src, dst  netip.Addr
	proto     uint8
	port      uint16
	app, from string
	estimated bool
}

type flowSum struct {
	bytes, packets, scaled uint64
	unscaled               bool
}

func (s *flowSum) add(bytes, packets, scaled uint64, rated bool) {
	s.bytes, s.packets, s.scaled = s.bytes+bytes, s.packets+packets, s.scaled+scaled
	s.unscaled = s.unscaled || !rated
}

type flowBucket struct {
	owner      FlowOwner
	minute     time.Time
	keys       map[flowKey]*flowSum
	other      flowSum
	leftover   bool // other holds traffic
	guessed    bool // some of other was placed by receipt time
	overflowed uint64
}

// flowMinutes is one exporter's minutes. Its lock is held while a datagram is
// summed, so a slow one delays only its own exporter.
type flowMinutes struct {
	mu      sync.Mutex
	buckets map[int64]*flowBucket
	keys    int
	over    [2]uint64 // flows past the exporter's share, and past the table, since Over
	gone    bool      // emptied and forgotten. Whoever was waiting for it looks again.
}

// FlowAgg sums decoded flows into minutes. Memory is bounded by MaxKeys however
// many distinct conversations the exporters report. Minutes are not keys: an
// exporter past its share still has one row in each minute it names, and at
// one time of receipt it can name flowWindow of them.
type FlowAgg struct {
	MaxKeys, MaxExporterKeys int

	mu        sync.Mutex // guards exporters only, never held while flows are summed
	exporters map[FlowOwner]*flowMinutes
	held      atomic.Int64
}

func NewFlowAgg() *FlowAgg {
	return &FlowAgg{MaxKeys: flowKeys, MaxExporterKeys: flowShare, exporters: map[FlowOwner]*flowMinutes{}}
}

// Keys returns how many keys are held.
func (a *FlowAgg) Keys() int { return int(a.held.Load()) }

// Minutes returns how many exporter minutes are held.
func (a *FlowAgg) Minutes() int {
	n := 0
	for _, m := range a.all() {
		m.mu.Lock()
		n += len(m.buckets)
		m.mu.Unlock()
	}
	return n
}

// lock returns the exporter's minutes, locked.
func (a *FlowAgg) lock(owner FlowOwner) *flowMinutes {
	for {
		a.mu.Lock()
		m := a.exporters[owner]
		if m == nil {
			m = &flowMinutes{buckets: map[int64]*flowBucket{}}
			a.exporters[owner] = m
		}
		a.mu.Unlock()
		m.mu.Lock()
		if !m.gone {
			return m
		}
		m.mu.Unlock()
	}
}

func (a *FlowAgg) all() map[FlowOwner]*flowMinutes {
	a.mu.Lock()
	defer a.mu.Unlock()
	return maps.Clone(a.exporters)
}

// reserve takes one key from the table, or reports that it is full.
func (a *FlowAgg) reserve() bool {
	for {
		held := a.held.Load()
		if held >= int64(a.MaxKeys) {
			return false
		}
		if a.held.CompareAndSwap(held, held+1) {
			return true
		}
	}
}

// servicePort picks the port that names the service: a well-known or low port
// if exactly one side has one, otherwise the lower of the two.
func servicePort(proto uint8, a, b uint16) uint16 {
	known := func(port uint16) bool {
		return port != 0 && (port < 1024 || portApps[uint32(proto)<<16|uint32(port)] != "")
	}
	if known(a) != known(b) {
		if known(a) {
			return a
		}
		return b
	}
	return min(a, b)
}

// share returns total*part/whole without overflow.
func share(total uint64, part, whole time.Duration) uint64 {
	hi, lo := bits.Mul64(total, uint64(part))
	q, _ := bits.Div64(hi, lo, uint64(whole))
	return q
}

// Add places each flow in the minutes it covered.
func (a *FlowAgg) Add(owner FlowOwner, flows []Flow, received time.Time) {
	m := a.lock(owner)
	defer m.mu.Unlock()
	for _, f := range flows {
		first, last, guessed := f.First, f.Last, false
		if last.IsZero() || first.IsZero() || first.After(last) || last.After(received.Add(flowEarly)) || last.Before(received.Add(-flowLate)) {
			// The clock is wrong. A duration that is in order comes from the
			// exporter's uptime counter and still holds, so the flow ends at receipt.
			lasted := time.Duration(0)
			if !first.IsZero() && last.After(first) {
				lasted = min(last.Sub(first), flowSpan)
			}
			first, last, guessed = received.Add(-lasted), received, true
		}
		if last.Sub(first) > flowSpan {
			first = last.Add(-flowSpan)
		}
		key := flowKey{f.InIf, f.OutIf, f.Src, f.Dst, f.Proto, servicePort(f.Proto, f.SrcPort, f.DstPort), f.App, f.AppSource, guessed}
		rated := f.Rate > 0
		var scaled uint64
		if rated {
			scaled = uint64(math.Round(float64(f.Bytes) * f.Rate))
		}
		whole, end := last.Sub(first), last.Truncate(time.Minute)
		left := [3]uint64{f.Bytes, f.Packets, scaled}
		for minute := first.Truncate(time.Minute); !minute.After(end); minute = minute.Add(time.Minute) {
			part := left
			if minute.Before(end) { // the last minute takes what the division left over
				from, to := first, minute.Add(time.Minute)
				if minute.After(from) {
					from = minute
				}
				for i, total := range [3]uint64{f.Bytes, f.Packets, scaled} {
					part[i] = share(total, to.Sub(from), whole)
					left[i] -= part[i]
				}
			}
			if part != [3]uint64{} { // a minute the flow only touched gets no row
				a.put(m, owner, minute, key, part, rated)
			}
		}
	}
}

func (a *FlowAgg) put(m *flowMinutes, owner FlowOwner, minute time.Time, key flowKey, part [3]uint64, rated bool) {
	b := m.buckets[minute.Unix()]
	if b == nil {
		b = &flowBucket{owner: owner, minute: minute, keys: map[flowKey]*flowSum{}}
		m.buckets[minute.Unix()] = b
	}
	sum := b.keys[key]
	if sum == nil {
		if shared := m.keys >= a.MaxExporterKeys; shared || !a.reserve() {
			// A full table is counted before a full share, as the key would fit in neither.
			if shared && a.held.Load() < int64(a.MaxKeys) {
				m.over[0]++
			} else {
				m.over[1]++
			}
			b.other.add(part[0], part[1], part[2], rated)
			b.leftover, b.guessed = true, b.guessed || key.estimated
			b.overflowed++
			return
		}
		sum = &flowSum{}
		b.keys[key] = sum
		m.keys++
	}
	sum.add(part[0], part[1], part[2], rated)
}

func (s flowSum) row() FlowRow {
	r := FlowRow{Bytes: s.bytes, Packets: s.packets}
	if !s.unscaled {
		r.Estimated = &s.scaled
	}
	return r
}

// Over returns, per exporter, how many flows lost their detail because the
// exporter was past its own share and because the whole table was full, since
// the last call.
func (a *FlowAgg) Over() map[FlowOwner][2]uint64 {
	over := map[FlowOwner][2]uint64{}
	for owner, m := range a.all() {
		m.mu.Lock()
		if m.over != [2]uint64{} {
			over[owner], m.over = m.over, [2]uint64{}
		}
		m.mu.Unlock()
	}
	return over
}

// Emit returns every minute that ended at least 90 seconds before now, and
// forgets it. Data that arrives for it afterwards is emitted as another batch.
func (a *FlowAgg) Emit(now time.Time) []FlowBatch {
	// A minute is taken under its exporter's lock and sorted with no lock held.
	var ready []*flowBucket
	for owner, m := range a.all() {
		m.mu.Lock()
		for id, b := range m.buckets {
			if now.Sub(b.minute) < time.Minute+flowSettle {
				continue
			}
			delete(m.buckets, id)
			m.keys -= len(b.keys)
			a.held.Add(-int64(len(b.keys)))
			ready = append(ready, b)
		}
		m.gone = m.gone || len(m.buckets) == 0 && m.over == [2]uint64{}
		gone := m.gone
		m.mu.Unlock()
		if gone {
			a.mu.Lock()
			if a.exporters[owner] == m {
				delete(a.exporters, owner)
			}
			a.mu.Unlock()
		}
	}
	out := make([]FlowBatch, 0, len(ready))
	for _, b := range ready {
		type entry struct {
			key flowKey
			sum *flowSum
		}
		all := make([]entry, 0, len(b.keys))
		for key, sum := range b.keys {
			all = append(all, entry{key, sum})
		}
		if len(all) > flowTop {
			// Ties break on the key so the same input always keeps the same rows.
			slices.SortFunc(all, func(x, y entry) int {
				return cmp.Or(cmp.Compare(y.sum.bytes, x.sum.bytes), x.key.src.Compare(y.key.src), x.key.dst.Compare(y.key.dst),
					cmp.Compare(x.key.port, y.key.port), cmp.Compare(x.key.proto, y.key.proto))
			})
			for _, e := range all[flowTop:] {
				b.other.add(e.sum.bytes, e.sum.packets, e.sum.scaled, !e.sum.unscaled)
				b.leftover, b.guessed = true, b.guessed || e.key.estimated
			}
			all = all[:flowTop]
		}
		batch := FlowBatch{Owner: b.owner, Minute: b.minute, Rows: make([]FlowRow, 0, len(all)+1), Overflowed: b.overflowed}
		for _, e := range all {
			r := e.sum.row()
			r.InIf, r.OutIf, r.Src, r.Dst, r.Proto, r.ServicePort = e.key.in, e.key.out, e.key.src, e.key.dst, e.key.proto, e.key.port
			r.App, r.AppSource, r.TimeEstimated = e.key.app, e.key.from, e.key.estimated
			batch.Rows = append(batch.Rows, r)
		}
		if b.leftover {
			r := b.other.row()
			r.TimeEstimated = b.guessed
			batch.Rows = append(batch.Rows, r)
		}
		out = append(out, batch)
	}
	return out
}
