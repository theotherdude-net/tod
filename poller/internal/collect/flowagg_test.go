package collect

import (
	"fmt"
	"math/rand"
	"net/netip"
	"runtime"
	"sync"
	"testing"
	"time"
)

var (
	noon  = time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)
	owner = FlowOwner{TenantID: "tenant-a", DeviceID: "device-1"}
)

func flow(first, last time.Duration, bytes uint64, src string, sport, dport uint16) Flow {
	return Flow{First: noon.Add(first), Last: noon.Add(last), InIf: 1, OutIf: 2, Src: ip(src), Dst: ip("198.51.100.20"),
		Proto: 6, SrcPort: sport, DstPort: dport, Bytes: bytes, Packets: bytes / 100}
}

// minutes sums what was emitted, by minute offset from noon.
func minutes(batches []FlowBatch) map[int]uint64 {
	got := map[int]uint64{}
	for _, b := range batches {
		for _, r := range b.Rows {
			got[int(b.Minute.Sub(noon)/time.Minute)] += r.Bytes
		}
	}
	return got
}

func same(t *testing.T, name string, got, want map[int]uint64) {
	t.Helper()
	if len(got) != len(want) {
		t.Errorf("%s: got %v, want %v", name, got, want)
		return
	}
	for k, v := range want {
		if got[k] != v {
			t.Errorf("%s: got %v, want %v", name, got, want)
			return
		}
	}
}

func TestFlowAggSpreadsBytesOverMinutes(t *testing.T) {
	for name, c := range map[string]struct {
		flow Flow
		want map[int]uint64
	}{
		"inside one minute":            {flow(10*time.Second, 40*time.Second, 1200, "192.0.2.10", 51000, 443), map[int]uint64{0: 1200}},
		"no duration":                  {flow(90*time.Second, 90*time.Second, 1200, "192.0.2.10", 51000, 443), map[int]uint64{1: 1200}},
		"by overlap":                   {flow(30*time.Second, 150*time.Second, 1200, "192.0.2.10", 51000, 443), map[int]uint64{0: 300, 1: 600, 2: 300}},
		"remainder to the last minute": {flow(0, 180*time.Second-time.Millisecond, 1000, "192.0.2.10", 51000, 443), map[int]uint64{0: 333, 1: 333, 2: 334}},
		"a 30-minute flow that arrives late": {flow(-30*time.Minute, 0, 30_000, "192.0.2.10", 51000, 443), func() map[int]uint64 {
			m := map[int]uint64{}
			for i := -30; i < 0; i++ {
				m[i] = 1000
			}
			return m
		}()},
		"longer than an hour keeps its last hour": {flow(-3*time.Hour, 0, 60_000, "192.0.2.10", 51000, 443), func() map[int]uint64 {
			m := map[int]uint64{}
			for i := -60; i < 0; i++ {
				m[i] = 1000
			}
			return m
		}()},
	} {
		a := NewFlowAgg()
		a.Add(owner, []Flow{c.flow}, noon.Add(time.Minute))
		same(t, name, minutes(a.Emit(noon.Add(time.Hour))), c.want)
	}
}

func TestFlowAggBadClocksEndAtReceipt(t *testing.T) {
	received := noon.Add(5*time.Minute + 20*time.Second)
	// A wrong clock still measures how long a flow lasted, so a flow that says
	// it lasted a minute is spread over the minute before receipt.
	for name, f := range map[string]Flow{
		"1970":      {First: time.Unix(100, 0), Last: time.Unix(160, 0), Src: ip("192.0.2.10"), Dst: ip("198.51.100.20"), Bytes: 500},
		"tomorrow":  flow(24*time.Hour, 24*time.Hour+time.Minute, 500, "192.0.2.10", 1, 2),
		"hours ago": flow(-5*time.Hour, -5*time.Hour+time.Minute, 500, "192.0.2.10", 1, 2),
	} {
		a := NewFlowAgg()
		a.Add(owner, []Flow{f}, received)
		got := a.Emit(noon.Add(time.Hour))
		same(t, name, minutes(got), map[int]uint64{4: 333, 5: 167})
		for _, b := range got {
			if len(b.Rows) != 1 || !b.Rows[0].TimeEstimated {
				t.Errorf("%s: %+v", name, b)
			}
		}
	}
	// With no duration to go by, everything lands in the minute of receipt.
	for name, f := range map[string]Flow{
		"no time":               {Src: ip("192.0.2.10"), Dst: ip("198.51.100.20"), Bytes: 500},
		"no start":              {Last: time.Unix(160, 0), Src: ip("192.0.2.10"), Dst: ip("198.51.100.20"), Bytes: 500},
		"ends before it starts": flow(2*time.Minute, time.Minute, 500, "192.0.2.10", 1, 2),
	} {
		a := NewFlowAgg()
		a.Add(owner, []Flow{f}, received)
		got := a.Emit(noon.Add(time.Hour))
		if len(got) != 1 || len(got[0].Rows) != 1 || !got[0].Minute.Equal(noon.Add(5*time.Minute)) ||
			!got[0].Rows[0].TimeEstimated || got[0].Rows[0].Bytes != 500 {
			t.Errorf("%s: %+v", name, got)
		}
	}
	// A router without a clock source and the default 30-minute timeout: the
	// traffic is spread over the half hour it took, not put in one minute.
	a := NewFlowAgg()
	long := Flow{First: time.Unix(0, 0), Last: time.Unix(1800, 0), Src: ip("192.0.2.10"), Dst: ip("198.51.100.20"), Bytes: 30_000}
	a.Add(owner, []Flow{long}, noon.Add(30*time.Minute))
	spread := minutes(a.Emit(noon.Add(2 * time.Hour)))
	if len(spread) != 30 || spread[0] != 1000 || spread[29] != 1000 {
		t.Errorf("%v", spread)
	}
	// Longer than an hour keeps the hour before receipt.
	long.Last = time.Unix(3*3600, 0)
	a.Add(owner, []Flow{long}, noon.Add(time.Hour))
	if spread = minutes(a.Emit(noon.Add(3 * time.Hour))); len(spread) != 60 || spread[0] != 500 {
		t.Errorf("%v", spread)
	}
	a.Add(owner, []Flow{flow(0, time.Second, 500, "192.0.2.10", 1, 2)}, received)
	if got := a.Emit(noon.Add(time.Hour)); got[0].Rows[0].TimeEstimated {
		t.Errorf("a usable time was marked as estimated")
	}
}

func TestFlowAggServicePort(t *testing.T) {
	for _, c := range []struct {
		proto      uint8
		a, b, want uint16
	}{
		{6, 51000, 443, 443}, {6, 443, 51000, 443}, // well known and low
		{6, 8291, 2000, 8291}, {6, 2000, 8291, 8291}, // well known above 1024 wins over a lower unknown port
		{6, 22, 80, 22},           // both known: the lower
		{17, 40000, 50000, 40000}, // neither known: the lower
		{6, 900, 50000, 900},      // below 1024
		{1, 0, 0, 0},
	} {
		if got := servicePort(c.proto, c.a, c.b); got != c.want {
			t.Errorf("proto %d ports %d and %d: got %d, want %d", c.proto, c.a, c.b, got, c.want)
		}
	}
	// Both directions of a conversation share a service port but stay separate rows.
	a := NewFlowAgg()
	back := flow(0, time.Second, 300, "198.51.100.20", 443, 51000)
	back.Dst = ip("192.0.2.10")
	a.Add(owner, []Flow{flow(0, time.Second, 100, "192.0.2.10", 51000, 443), flow(2*time.Second, 3*time.Second, 100, "192.0.2.10", 51001, 443), back}, noon)
	got := a.Emit(noon.Add(time.Hour))
	if len(got) != 1 || len(got[0].Rows) != 2 {
		t.Fatalf("%+v", got)
	}
	for _, r := range got[0].Rows {
		if r.ServicePort != 443 || (r.Src == ip("192.0.2.10") && r.Bytes != 200) || (r.Src == ip("198.51.100.20") && r.Bytes != 300) {
			t.Errorf("%+v", r)
		}
	}
}

func TestFlowAggKeepsTheTopThousandPerMinute(t *testing.T) {
	a := NewFlowAgg()
	var flows []Flow
	var total uint64
	for i := 0; i < 1500; i++ {
		f := flow(0, time.Second, uint64(1000+i), netip.AddrFrom4([4]byte{192, 0, 2, 1}).String(), uint16(10000+i), 443)
		f.Src = netip.AddrFrom4([4]byte{203, 0, byte(i >> 8), byte(i)})
		flows, total = append(flows, f), total+f.Bytes
	}
	a.Add(owner, flows, noon)
	got := a.Emit(noon.Add(time.Hour))
	if len(got) != 1 || len(got[0].Rows) != flowTop+1 {
		t.Fatalf("%d batches, %d rows", len(got), len(got[0].Rows))
	}
	var sum, other, least uint64
	least = 1 << 62
	for _, r := range got[0].Rows {
		sum += r.Bytes
		if !r.Src.IsValid() {
			if r.Dst.IsValid() || other != 0 {
				t.Fatalf("one row with no addresses takes the rest: %+v", r)
			}
			other = r.Bytes
		} else {
			least = min(least, r.Bytes)
		}
	}
	// The 500 smallest are 1000..1499.
	if sum != total || other != 500*1000+499*500/2 || least != 1500 {
		t.Errorf("sum %d of %d, other %d, smallest kept %d", sum, total, other, least)
	}
}

func TestFlowAggStaysInsideItsKeyLimit(t *testing.T) {
	a := NewFlowAgg()
	a.MaxKeys = 100
	var flows []Flow
	var total uint64
	// A port scan: every flow is a new key.
	for i := 0; i < 5000; i++ {
		f := flow(0, time.Second, 60, "192.0.2.10", 40000, uint16(i+1))
		f.Dst = netip.AddrFrom4([4]byte{198, 51, byte(i >> 8), byte(i)})
		flows, total = append(flows, f), total+f.Bytes
	}
	a.Add(owner, flows, noon)
	if a.Keys() != 100 {
		t.Fatalf("holding %d keys", a.Keys())
	}
	got := a.Emit(noon.Add(time.Hour))
	var sum uint64
	for _, r := range got[0].Rows {
		sum += r.Bytes
	}
	if len(got) != 1 || len(got[0].Rows) != 101 || sum != total || got[0].Overflowed != 4900 {
		t.Errorf("%d rows, %d of %d bytes, %d flows over the limit", len(got[0].Rows), sum, total, got[0].Overflowed)
	}
	if a.Keys() != 0 {
		t.Errorf("%d keys left after emitting", a.Keys())
	}
}

func TestFlowAggEmitsAMinuteNinetySecondsAfterItEnds(t *testing.T) {
	a := NewFlowAgg()
	a.Add(owner, []Flow{flow(10*time.Second, 20*time.Second, 100, "192.0.2.10", 51000, 443)}, noon.Add(21*time.Second))
	other := FlowOwner{TenantID: "tenant-b", DeviceID: "device-9"}
	a.Add(other, []Flow{flow(10*time.Second, 20*time.Second, 7, "192.0.2.10", 51000, 443)}, noon.Add(21*time.Second))
	if got := a.Emit(noon.Add(150*time.Second - time.Millisecond)); len(got) != 0 {
		t.Fatalf("emitted early: %+v", got)
	}
	got := a.Emit(noon.Add(150 * time.Second))
	if len(got) != 2 {
		t.Fatalf("two exporters, two batches: %+v", got)
	}
	for _, b := range got {
		want := uint64(100)
		if b.Owner == other {
			want = 7
		}
		if (b.Owner != owner && b.Owner != other) || !b.Minute.Equal(noon) || len(b.Rows) != 1 || b.Rows[0].Bytes != want {
			t.Errorf("exporters are never added together: %+v", b)
		}
	}
	if got = a.Emit(noon.Add(time.Hour)); len(got) != 0 {
		t.Errorf("emitted twice: %+v", got)
	}
	// Later data for an emitted minute goes out as another batch.
	a.Add(owner, []Flow{flow(30*time.Second, 40*time.Second, 55, "192.0.2.10", 51000, 443)}, noon.Add(10*time.Minute))
	got = a.Emit(noon.Add(10 * time.Minute))
	if len(got) != 1 || !got[0].Minute.Equal(noon) || got[0].Rows[0].Bytes != 55 {
		t.Errorf("late batch: %+v", got)
	}
}

func TestFlowAggEstimatesOnlyWhenEveryFlowHasARate(t *testing.T) {
	a := NewFlowAgg()
	sampled := flow(0, time.Second, 100, "192.0.2.10", 51000, 443)
	sampled.Rate, sampled.RateSource = 10, "exporter"
	fractional := flow(0, time.Second, 100, "192.0.2.11", 51000, 443)
	fractional.Rate = 1.5
	mixed := flow(0, time.Second, 100, "192.0.2.12", 51000, 443)
	a.Add(owner, []Flow{sampled, sampled, fractional, mixed}, noon)
	mixed.Rate = 10
	a.Add(owner, []Flow{mixed}, noon)
	for _, r := range a.Emit(noon.Add(time.Hour))[0].Rows {
		switch r.Src {
		case ip("192.0.2.10"):
			if r.Bytes != 200 || r.Estimated == nil || *r.Estimated != 2000 {
				t.Errorf("%+v", r)
			}
		case ip("192.0.2.11"):
			if r.Estimated == nil || *r.Estimated != 150 {
				t.Errorf("%+v", r)
			}
		default:
			if r.Bytes != 200 || r.Estimated != nil {
				t.Errorf("one flow without a rate leaves the row unscaled: %+v", r)
			}
		}
	}
}

// Whatever the order, every input byte and packet comes out once, in the same minutes.
func TestFlowAggConservesBytes(t *testing.T) {
	random := rand.New(rand.NewSource(20261224))
	var flows []Flow
	var bytes, packets uint64
	for i := 0; i < 20_000; i++ {
		start := time.Duration(random.Intn(3600)) * time.Second
		f := flow(start, start+time.Duration(random.Intn(400_000))*time.Millisecond, uint64(random.Intn(1_000_000)),
			"192.0.2.10", uint16(random.Intn(60000)), uint16(random.Intn(200)))
		f.Src = netip.AddrFrom4([4]byte{192, 0, 2, byte(random.Intn(250))})
		f.Packets = uint64(random.Intn(1000))
		flows, bytes, packets = append(flows, f), bytes+f.Bytes, packets+f.Packets
	}
	run := func(order []Flow, limit int) map[int]uint64 {
		a := NewFlowAgg()
		a.MaxKeys = limit
		for len(order) > 0 {
			n := min(len(order), 1+random.Intn(30))
			a.Add(owner, order[:n], noon.Add(2*time.Hour))
			order = order[n:]
		}
		var b, p uint64
		got := a.Emit(noon.Add(4 * time.Hour))
		for _, batch := range got {
			if len(batch.Rows) > flowTop+1 {
				t.Fatalf("%d rows in one batch", len(batch.Rows))
			}
			for _, r := range batch.Rows {
				b, p = b+r.Bytes, p+r.Packets
			}
		}
		if b != bytes || p != packets {
			t.Fatalf("limit %d: %d of %d bytes, %d of %d packets", limit, b, bytes, p, packets)
		}
		return minutes(got)
	}
	want := run(flows, flowKeys)
	for i := 0; i < 3; i++ {
		shuffled := append([]Flow(nil), flows...)
		random.Shuffle(len(shuffled), func(i, j int) { shuffled[i], shuffled[j] = shuffled[j], shuffled[i] })
		same(t, "shuffled", run(shuffled, flowKeys), want)
		same(t, "shuffled at a low key limit", run(shuffled, 500), want)
	}
}

// One exporter's scan fills its own share. Another organization's conversations keep their detail.
func TestFlowAggOneExporterCannotTakeTheTable(t *testing.T) {
	a := NewFlowAgg()
	scanner := FlowOwner{TenantID: "tenant-b", DeviceID: "device-9"}
	batch := make([]Flow, 1000)
	for round := 0; round < 300; round++ {
		for i := range batch {
			n := round*1000 + i
			// Old timestamps across the accepted window, every key new.
			batch[i] = flow(-time.Duration(n%120)*time.Minute, -time.Duration(n%120)*time.Minute+time.Second, 60, "192.0.2.10", 40000, uint16(n))
			batch[i].Dst = netip.AddrFrom4([4]byte{198, byte(n >> 16), byte(n >> 8), byte(n)})
		}
		a.Add(scanner, batch, noon)
	}
	if a.Keys() != flowShare {
		t.Fatalf("the scanner holds %d keys", a.Keys())
	}
	a.Add(owner, []Flow{flow(0, time.Second, 100, "192.0.2.10", 51000, 443), flow(0, time.Second, 200, "192.0.2.11", 51000, 443)}, noon)
	rows, worst := 0, 0
	for _, b := range a.Emit(noon.Add(time.Hour)) {
		if b.Owner == owner {
			if len(b.Rows) != 2 || !b.Rows[0].Src.IsValid() || !b.Rows[1].Src.IsValid() || b.Overflowed != 0 {
				t.Errorf("the other organization lost detail: %+v", b)
			}
			continue
		}
		rows += len(b.Rows)
		worst = max(worst, len(b.Rows))
	}
	// What one hostile exporter can make the collector publish in a tick.
	t.Logf("rows published for the scanner: %d in total, at most %d in one minute", rows, worst)
	if rows > flowShare+120 || worst > flowTop+1 {
		t.Errorf("%d rows, %d in one minute", rows, worst)
	}
}

// Scans from twenty exporters at once, a million different conversations in one minute.
func TestFlowAggMemoryStaysFlatUnderAScan(t *testing.T) {
	if testing.Short() {
		t.Skip("allocates for a million flows")
	}
	a := NewFlowAgg()
	heap := func() uint64 {
		var m runtime.MemStats
		runtime.GC()
		runtime.ReadMemStats(&m)
		return m.HeapAlloc
	}
	before := heap()
	batch := make([]Flow, 1000)
	var at [2]uint64
	for round := 0; round < 1000; round++ {
		for i := range batch {
			n := round*1000 + i
			batch[i] = flow(0, time.Second, 60, "192.0.2.10", 40000, uint16(n))
			batch[i].Dst = netip.AddrFrom4([4]byte{198, byte(n >> 16), byte(n >> 8), byte(n)})
		}
		a.Add(FlowOwner{TenantID: "tenant-a", DeviceID: fmt.Sprint("device-", round%20)}, batch, noon)
		if round == 199 || round == 999 {
			at[round/999] = heap() - before
		}
	}
	t.Logf("heap with 200,000 keys: %.1f MiB; after 1,000,000 flows: %.1f MiB", float64(at[0])/(1<<20), float64(at[1])/(1<<20))
	if a.Keys() != flowKeys || at[1] > at[0]+at[0]/10 || at[1] > 64<<20 {
		t.Errorf("%d keys, %d bytes at the limit, %d bytes at the end", a.Keys(), at[0], at[1])
	}
	got := a.Emit(noon.Add(time.Hour))
	var over uint64
	for _, b := range got {
		over += b.Overflowed
		if len(b.Rows) > flowTop+1 {
			t.Errorf("%d rows in one minute", len(b.Rows))
		}
	}
	if len(got) != 20 || over != 800_000 {
		t.Errorf("%d batches, %d over the limit", len(got), over)
	}
	runtime.KeepAlive(a)
}

// placed counts minute parts: with every key distinct, each part either took a key or went over a limit.
func placed(batches []FlowBatch, keys int) (parts int, bytes, packets uint64) {
	parts = keys
	for _, b := range batches {
		parts += int(b.Overflowed)
		for _, r := range b.Rows {
			bytes, packets = bytes+r.Bytes, packets+r.Packets
		}
	}
	return parts, bytes, packets
}

// The table limit holds when exporters are summed at the same time.
func TestFlowAggKeyLimitHoldsAcrossExporters(t *testing.T) {
	a := NewFlowAgg()
	a.MaxKeys = 1000
	var wait sync.WaitGroup
	for n := 0; n < 8; n++ {
		wait.Go(func() {
			batch := make([]Flow, 50)
			for round := 0; round < 20; round++ {
				for i := range batch {
					batch[i] = flow(0, time.Second, 60, "192.0.2.10", 40000, 443)
					batch[i].Dst = netip.AddrFrom4([4]byte{198, 51, byte(round), byte(i)})
				}
				a.Add(FlowOwner{TenantID: "tenant-a", DeviceID: fmt.Sprint("device-", n)}, batch, noon)
				if a.Keys() > 1000 {
					t.Errorf("holding %d keys", a.Keys())
				}
			}
		})
	}
	wait.Wait()
	keys := a.Keys()
	over := uint64(0)
	for _, n := range a.Over() {
		over += n[1]
		if n[0] != 0 {
			t.Errorf("counted against a share: %v", n)
		}
	}
	got := a.Emit(noon.Add(time.Hour))
	parts, bytes, _ := placed(got, keys)
	if keys != 1000 || parts != 8000 || over != 7000 || bytes != 8000*60 || len(got) != 8 || a.Keys() != 0 {
		t.Errorf("%d keys, %d parts, %d over, %d bytes, %d batches, %d keys left", keys, parts, over, bytes, len(got), a.Keys())
	}
}

// An exporter past its share still has a row in each minute it names. Those
// minutes are bounded by the times that are accepted, not by the key limits.
func TestFlowAggHoldsABoundedNumberOfMinutesPerExporter(t *testing.T) {
	a := NewFlowAgg()
	a.MaxExporterKeys = 10
	var flows []Flow
	var total uint64
	for at := -30 * time.Hour; at < 30*time.Hour; at += 20 * time.Second {
		f := flow(at, at+time.Duration(len(flows)%4000)*time.Second, 60, "192.0.2.10", 40000, 443)
		f.Dst = netip.AddrFrom4([4]byte{198, 51, byte(len(flows) >> 8), byte(len(flows))})
		flows = append(flows, f)
	}
	sum := func(batches []FlowBatch) {
		for _, b := range batches {
			for _, r := range b.Rows {
				total += r.Bytes
			}
		}
	}
	for i := 0; i < len(flows); i += 100 {
		a.Add(owner, flows[i:i+100], noon)
	}
	// The oldest and the newest minutes that can be named, and all between.
	for _, last := range []time.Duration{-flowLate, -time.Hour, 0, flowEarly} {
		a.Add(owner, []Flow{flow(last-flowSpan, last, 6100, "192.0.2.10", 40000, 443)}, noon)
		total -= 6100 - 60
	}
	if a.Minutes() != flowWindow || a.Keys() != 10 {
		t.Fatalf("%d minutes of %d, %d keys", a.Minutes(), flowWindow, a.Keys())
	}
	// Receipt moves on, and the publisher takes what has settled every ten seconds.
	for tick := 1; tick <= 360; tick++ {
		now := noon.Add(time.Duration(tick) * 10 * time.Second)
		sum(a.Emit(now))
		a.Add(owner, flows[tick*20:tick*20+100], now)
		a.Add(owner, flows[len(flows)-tick*20-100:len(flows)-tick*20], now)
		if a.Minutes() > flowWindow+1 || a.Keys() > 10 {
			t.Fatalf("after %s: %d minutes, %d keys", now.Sub(noon), a.Minutes(), a.Keys())
		}
	}
	sum(a.Emit(noon.Add(6 * time.Hour)))
	if want := uint64(len(flows)+360*200+4) * 60; total != want || a.Minutes() != 0 || a.Keys() != 0 {
		t.Errorf("%d of %d bytes, %d minutes and %d keys left", total, want, a.Minutes(), a.Keys())
	}
}
