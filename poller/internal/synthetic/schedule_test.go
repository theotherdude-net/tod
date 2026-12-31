package synthetic

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/netip"
	"runtime"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/alicebob/miniredis/v2"
	"github.com/bsm/redislock"
	"github.com/redis/go-redis/v9"

	"github.com/theotherdude-net/tod/poller/internal/bus"
)

type listSource struct {
	mu     sync.Mutex
	checks []Check
	err    error
	calls  int
}

func (l *listSource) set(checks []Check, err error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.checks, l.err = checks, err
}

func (l *listSource) Checks(context.Context) ([]Check, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.calls++
	return append([]Check(nil), l.checks...), l.err
}

type memSink struct {
	mu     sync.Mutex
	events []bus.CheckResultEvent
	err    error
}

func (m *memSink) PublishCheck(_ context.Context, e bus.CheckResultEvent) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.err != nil {
		return m.err
	}
	m.events = append(m.events, e)
	return nil
}

func (m *memSink) all() []bus.CheckResultEvent {
	m.mu.Lock()
	defer m.mu.Unlock()
	return append([]bus.CheckResultEvent(nil), m.events...)
}

type tally struct {
	mu sync.Mutex
	n  map[string]int
}

func (c *tally) add(outcome string, n int) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.n == nil {
		c.n = map[string]int{}
	}
	c.n[outcome] += n
}

func (c *tally) get(outcome string) int {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.n[outcome]
}

type freeLock struct {
	calls atomic.Int64
	err   error
}

func (l *freeLock) Obtain(context.Context, string, time.Duration) (bool, error) {
	l.calls.Add(1)
	return l.err == nil, l.err
}

func checkID(tenant, n int) (string, string) {
	return fmt.Sprintf("00000000-0000-4000-8000-%06d%06d", tenant, n), fmt.Sprintf("00000000-0000-4000-8000-%012d", tenant)
}

func someCheck(tenant, n int, interval time.Duration) Check {
	id, org := checkID(tenant, n)
	return Check{ID: id, TenantID: org, Kind: "tcp", Target: "203.0.113.10", Port: 80, Interval: interval, Timeout: time.Second}
}

type harness struct {
	s      *Scheduler
	source *listSource
	sink   *memSink
	lock   *freeLock
	counts *tally
	stop   func()
}

// start runs a scheduler whose checks do what run says instead of touching the network.
func start(t *testing.T, checks []Check, run func(context.Context, Check) Result, prepare ...func(*Scheduler)) *harness {
	t.Helper()
	h := &harness{source: &listSource{checks: checks}, sink: &memSink{}, lock: &freeLock{}, counts: &tally{}}
	h.s = NewScheduler(h.source, h.sink, h.lock, testGuard(t))
	h.s.Refresh = 20 * time.Millisecond
	h.s.count = h.counts.add
	if run != nil {
		h.s.run = func(ctx context.Context, _ *Guard, c Check, _ Dialer) Result { return run(ctx, c) }
	}
	h.s.dial = func(*Guard, string, netip.Prefix) Dialer { return newFake() }
	for _, change := range prepare {
		change(h.s)
	}
	h.launch(t)
	return h
}

func (h *harness) launch(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	finished := make(chan struct{})
	go func() { h.s.Run(ctx); close(finished) }()
	var once sync.Once
	h.stop = func() {
		once.Do(func() {
			cancel()
			select {
			case <-finished:
			case <-time.After(5 * time.Second):
				t.Error("the scheduler did not stop")
			}
		})
	}
	t.Cleanup(h.stop)
}

func eventually(t *testing.T, what string, ok func() bool) {
	t.Helper()
	for deadline := time.Now().Add(5 * time.Second); time.Now().Before(deadline); time.Sleep(5 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatalf("never happened: %s", what)
}

func okResult(context.Context, Check) Result { return Result{State: StateOK, Detail: map[string]any{}} }

func TestOverlapIsSkippedAndCounted(t *testing.T) {
	release := make(chan struct{})
	var started atomic.Int64
	h := start(t, []Check{someCheck(1, 1, 40*time.Millisecond)}, func(ctx context.Context, _ Check) Result {
		started.Add(1)
		select {
		case <-release:
		case <-ctx.Done():
		}
		return okResult(ctx, Check{})
	})
	// The first run is still going when the next three fall due. None of them starts.
	eventually(t, "three skipped runs", func() bool { return h.counts.get("skipped") >= 3 })
	if started.Load() != 1 || len(h.sink.all()) != 0 {
		t.Fatalf("started %d runs, published %d", started.Load(), len(h.sink.all()))
	}
	close(release)
	eventually(t, "the run after the slow one", func() bool { return started.Load() >= 2 && len(h.sink.all()) >= 2 })
	skipped := h.counts.get("skipped")
	time.Sleep(200 * time.Millisecond)
	if h.counts.get("skipped") != skipped {
		t.Fatalf("runs that did not overlap were counted as skipped: %d then %d", skipped, h.counts.get("skipped"))
	}
}

// limits starts tenants*each checks that all block, and reports how many ran at once.
func limits(t *testing.T, tenants, each int) (atOnce, peak, tenantPeak int) {
	t.Helper()
	var checks []Check
	for tenant := 1; tenant <= tenants; tenant++ {
		for n := 1; n <= each; n++ {
			checks = append(checks, someCheck(tenant, n, 100*time.Millisecond))
		}
	}
	release := make(chan struct{})
	var mu sync.Mutex
	active, perTenant, ran := 0, map[string]int{}, map[string]bool{}
	h := start(t, checks, func(ctx context.Context, c Check) Result {
		mu.Lock()
		active++
		perTenant[c.TenantID]++
		peak, tenantPeak = max(peak, active), max(tenantPeak, perTenant[c.TenantID])
		ran[c.ID] = true
		mu.Unlock()
		select {
		case <-release:
		case <-ctx.Done():
		}
		mu.Lock()
		active--
		perTenant[c.TenantID]--
		mu.Unlock()
		return okResult(ctx, c)
	})
	want := min(32, tenants*min(each, 4))
	eventually(t, "every allowed slot in use", func() bool { mu.Lock(); defer mu.Unlock(); return active >= want })
	time.Sleep(300 * time.Millisecond) // several more intervals fall due while the slots are taken
	mu.Lock()
	atOnce = active
	mu.Unlock()
	close(release)
	// The checks that waited get their turn once slots are free.
	eventually(t, "every check ran", func() bool { mu.Lock(); defer mu.Unlock(); return len(ran) == len(checks) })
	h.stop()
	mu.Lock()
	defer mu.Unlock()
	return atOnce, peak, tenantPeak
}

func TestAtMostFourRunsPerOrganization(t *testing.T) {
	// Three organizations with twelve checks each: 36 are due, 12 may run, and 32 slots exist.
	if atOnce, peak, tenantPeak := limits(t, 3, 12); atOnce != 12 || peak != 12 || tenantPeak != 4 {
		t.Fatalf("ran %d at once, peak %d, peak for one organization %d", atOnce, peak, tenantPeak)
	}
}

func TestAtMostThirtyTwoRuns(t *testing.T) {
	// Twelve organizations with four checks each: 48 are due and allowed, 32 may run.
	// Thirty-two slots can be shared out with no organization reaching four, so only the
	// limit is held here. TestAtMostFourRunsPerOrganization shows the four being reached.
	if atOnce, peak, tenantPeak := limits(t, 12, 4); atOnce != 32 || peak != 32 || tenantPeak > 4 {
		t.Fatalf("ran %d at once, peak %d, peak for one organization %d", atOnce, peak, tenantPeak)
	}
}

func TestStartOffsetIsStableAndSpread(t *testing.T) {
	const interval = time.Minute
	seconds := map[int64]bool{}
	base := time.Unix(1_800_000_000, 0)
	for n := 0; n < 200; n++ {
		c := someCheck(1, n, interval)
		off := offset(c.ID, interval)
		if off < 0 || off >= interval || off != offset(c.ID, interval) {
			t.Fatalf("offset %v", off)
		}
		seconds[int64(off/time.Second)] = true
		first := nextRun(c, base)
		if !first.After(base) || first.Sub(base) > interval {
			t.Fatalf("next run %v after %v", first, base)
		}
		// Every later run keeps the same place in the interval, from any starting point.
		if got := nextRun(c, first); got.Sub(first) != interval {
			t.Fatalf("second run %v after the first", got.Sub(first))
		}
		if got := nextRun(c, base.Add(17*time.Hour+123*time.Millisecond)); (got.UnixNano()-first.UnixNano())%int64(interval) != 0 {
			t.Fatalf("a later start moved the check within its interval")
		}
	}
	if len(seconds) < 40 {
		t.Fatalf("200 checks start in only %d different seconds of the minute", len(seconds))
	}
}

func TestTwoInstancesRunACheckOncePerInterval(t *testing.T) {
	mr := miniredis.RunT(t)
	check := someCheck(1, 1, 60*time.Millisecond)
	var hs []*harness
	for i := 0; i < 2; i++ {
		client := redis.NewClient(&redis.Options{Addr: mr.Addr()})
		t.Cleanup(func() { _ = client.Close() })
		h := &harness{source: &listSource{checks: []Check{check}}, sink: &memSink{}, counts: &tally{}}
		h.s = NewScheduler(h.source, h.sink, RedisLock{Client: redislock.New(client)}, testGuard(t))
		h.s.count = h.counts.add
		h.s.run = func(ctx context.Context, _ *Guard, c Check, _ Dialer) Result { return okResult(ctx, c) }
		h.launch(t)
		hs = append(hs, h)
	}
	eventually(t, "eight runs between the two", func() bool { return len(hs[0].sink.all())+len(hs[1].sink.all()) >= 8 })
	hs[0].stop()
	hs[1].stop()
	seen := map[string]int{}
	for _, h := range hs {
		for _, e := range h.sink.all() {
			seen[e.At]++
		}
	}
	for at, n := range seen {
		if n != 1 {
			t.Fatalf("the run of %s happened %d times", at, n)
		}
	}
	if locked := hs[0].counts.get("locked") + hs[1].counts.get("locked"); locked < 6 {
		t.Fatalf("only %d runs were left to the other instance", locked)
	}
}

func TestLockTroubleRunsNothing(t *testing.T) {
	var started atomic.Int64
	h := &harness{source: &listSource{checks: []Check{someCheck(1, 1, 30*time.Millisecond)}}, sink: &memSink{}, counts: &tally{},
		lock: &freeLock{err: errors.New("redis is away")}}
	h.s = NewScheduler(h.source, h.sink, h.lock, testGuard(t))
	h.s.count = h.counts.add
	h.s.run = func(ctx context.Context, _ *Guard, c Check, _ Dialer) Result { started.Add(1); return okResult(ctx, c) }
	h.launch(t)
	eventually(t, "three lock errors", func() bool { return h.counts.get("lock_error") >= 3 })
	if started.Load() != 0 || len(h.sink.all()) != 0 {
		t.Fatalf("ran %d checks without the lock", started.Load())
	}
}

func TestNoChecksCostNothing(t *testing.T) {
	time.Sleep(100 * time.Millisecond) // let earlier tests' goroutines end
	before := runtime.NumGoroutine()
	var dialers atomic.Int64
	h := start(t, nil, okResult, func(s *Scheduler) {
		s.dial = func(*Guard, string, netip.Prefix) Dialer { dialers.Add(1); return newFake() }
	})
	eventually(t, "five reloads", func() bool { h.source.mu.Lock(); defer h.source.mu.Unlock(); return h.source.calls >= 5 })
	// One goroutine: the loop that reloads the list.
	if now := runtime.NumGoroutine(); now > before+1 {
		t.Fatalf("%d goroutines before, %d with an idle runner", before, now)
	}
	if h.lock.calls.Load() != 0 || dialers.Load() != 0 || len(h.sink.all()) != 0 {
		t.Fatalf("an idle runner used the lock %d times and made %d dialers", h.lock.calls.Load(), dialers.Load())
	}
	// A check that appears starts running, and one that goes away stops.
	h.source.set([]Check{someCheck(1, 1, 30*time.Millisecond)}, nil)
	eventually(t, "the new check runs", func() bool { return len(h.sink.all()) >= 2 })
	h.source.set(nil, nil)
	time.Sleep(100 * time.Millisecond)
	settledAt := len(h.sink.all())
	time.Sleep(200 * time.Millisecond)
	if len(h.sink.all()) != settledAt {
		t.Fatalf("a removed check kept running: %d then %d results", settledAt, len(h.sink.all()))
	}
	if now := runtime.NumGoroutine(); now > before+1 {
		t.Fatalf("%d goroutines before, %d after the checks went away", before, now)
	}
}

func TestLoadFailureKeepsTheLastList(t *testing.T) {
	h := start(t, []Check{someCheck(1, 1, 30*time.Millisecond)}, okResult)
	eventually(t, "a first result", func() bool { return len(h.sink.all()) >= 1 })
	h.source.set(nil, errors.New("permission denied for table checks"))
	eventually(t, "load errors", func() bool { return h.counts.get("load_error") >= 3 })
	had := len(h.sink.all())
	eventually(t, "results while the list cannot be read", func() bool { return len(h.sink.all()) >= had+2 })
}

func TestResultIsPublishedAsRun(t *testing.T) {
	latency, loss := 4.5, 20.0
	check := someCheck(7, 3, 50*time.Millisecond)
	h := start(t, []Check{check}, func(context.Context, Check) Result {
		return Result{State: StateFail, LatencyMS: &latency, LossPct: &loss, Detail: map[string]any{"reason": "No reply."}}
	})
	eventually(t, "two results", func() bool { return len(h.sink.all()) >= 2 })
	h.stop()
	events := h.sink.all()
	first := events[0]
	if first.CheckID != check.ID || first.TenantID != check.TenantID || first.State != "fail" ||
		*first.LatencyMS != 4.5 || *first.LossPct != 20 || first.Detail["reason"] != "No reply." {
		t.Fatalf("event %+v", first)
	}
	// "at" is the instant the run was due, which is the same on every instance.
	a, err := time.Parse(time.RFC3339Nano, first.At)
	b, err2 := time.Parse(time.RFC3339Nano, events[1].At)
	if err != nil || err2 != nil || b.Sub(a) != check.Interval || a.Location() != time.UTC {
		t.Fatalf("at %q then %q", first.At, events[1].At)
	}
	if (a.UnixNano()-int64(offset(check.ID, check.Interval)))%int64(check.Interval) != 0 {
		t.Fatalf("at %q is not on the check's place in the interval", first.At)
	}
	if h.counts.get("fail") != len(events) {
		t.Fatalf("counted %d fails for %d results", h.counts.get("fail"), len(events))
	}
}

// A result that cannot be published is dropped and counted. The runner goes on running, and
// says so in the log once, not once for every result.
func TestPublishFailureIsCountedAndLoggedOnce(t *testing.T) {
	var log lockedBuffer
	previous := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&log, nil)))
	t.Cleanup(func() { slog.SetDefault(previous) })
	h := start(t, []Check{someCheck(1, 1, 30*time.Millisecond)}, okResult)
	h.sink.mu.Lock()
	h.sink.err = errors.New("no stream")
	h.sink.mu.Unlock()
	eventually(t, "publish errors", func() bool { return h.counts.get("publish_error") >= 5 })
	if lines := strings.Count(log.String(), "could not publish a check result"); lines != 1 {
		t.Fatalf("%d log lines for %d failed publishes:\n%s", lines, h.counts.get("publish_error"), log.String())
	}
	if h.counts.get("ok") != 0 {
		t.Fatalf("%d results counted as delivered", h.counts.get("ok"))
	}
	// When the stream is there again, results flow again.
	h.sink.mu.Lock()
	h.sink.err = nil
	h.sink.mu.Unlock()
	eventually(t, "results after the trouble", func() bool { return h.counts.get("ok") >= 2 })
}

type lockedBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (b *lockedBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Write(p)
}

func (b *lockedBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.String()
}

func TestTimeoutCancelsARunThroughTheScheduler(t *testing.T) {
	check := someCheck(1, 1, 400*time.Millisecond)
	check.Timeout, check.Tunnel = 100*time.Millisecond, ownTunnel
	var tunnel seen[netip.Prefix]
	var owner seen[string]
	h := start(t, []Check{check}, nil, func(s *Scheduler) { // the real Run
		s.dial = func(_ *Guard, org string, own netip.Prefix) Dialer {
			tunnel.set(own)
			owner.set(org)
			f := newFake()
			f.block = true // a target that never answers
			return f
		}
	})
	eventually(t, "a result", func() bool { return len(h.sink.all()) >= 1 })
	e := h.sink.all()[0]
	if reason, _ := e.Detail["reason"].(string); e.State != "fail" || reason != "The connection timed out." {
		t.Fatalf("event %+v", e)
	}
	if owner.get() != check.TenantID || owner.get() == "" {
		t.Fatalf("the run's network was made for organization %q, the check belongs to %q", owner.get(), check.TenantID)
	}
	if tunnel.get() != ownTunnel {
		t.Fatalf("the dialer was built for tunnel %v", tunnel.get())
	}
	if h.counts.get("skipped") != 0 {
		t.Fatal("a run that ended at its timeout made the next one overlap")
	}
}

func TestAPanicInOneCheckDoesNotStopTheRunner(t *testing.T) {
	bad, good := someCheck(1, 1, 30*time.Millisecond), someCheck(1, 2, 30*time.Millisecond)
	h := start(t, []Check{bad, good}, func(ctx context.Context, c Check) Result {
		if c.ID == bad.ID {
			panic("boom")
		}
		return okResult(ctx, c)
	})
	eventually(t, "results from both after the panic", func() bool {
		states := map[string]int{}
		for _, e := range h.sink.all() {
			states[e.CheckID+" "+e.State]++
		}
		return states[bad.ID+" error"] >= 2 && states[good.ID+" ok"] >= 2
	})
}

func TestStoppingEndsRunsAndPublishesNothingAfter(t *testing.T) {
	var started atomic.Int64
	h := start(t, []Check{someCheck(1, 1, 30*time.Millisecond)}, func(ctx context.Context, c Check) Result {
		started.Add(1)
		<-ctx.Done()
		return okResult(ctx, c)
	})
	eventually(t, "a run in flight", func() bool { return started.Load() == 1 })
	begun := time.Now()
	h.stop()
	if time.Since(begun) > 2*time.Second || len(h.sink.all()) != 0 {
		t.Fatalf("stop took %v, %d results published", time.Since(begun), len(h.sink.all()))
	}
}

func TestInvalidChecksAreNotScheduled(t *testing.T) {
	var ran seen[[]string]
	good := someCheck(1, 1, 30*time.Millisecond)
	noInterval, noID := someCheck(1, 2, 0), someCheck(1, 3, 30*time.Millisecond)
	noID.ID = ""
	h := start(t, []Check{noInterval, noID, good}, func(ctx context.Context, c Check) Result {
		ran.set(append(ran.get(), c.ID))
		return okResult(ctx, c)
	})
	eventually(t, "three runs", func() bool { return len(h.sink.all()) >= 3 })
	for _, id := range ran.get() {
		if id != good.ID {
			t.Fatalf("ran %q", id)
		}
	}
}
