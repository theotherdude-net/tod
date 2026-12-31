package synthetic

import (
	"context"
	"errors"
	"fmt"
	"hash/fnv"
	"log/slog"
	"net/netip"
	"sort"
	"sync"
	"time"

	"github.com/bsm/redislock"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promauto"

	"github.com/theotherdude-net/tod/poller/internal/bus"
)

const (
	maxRunning   = 32 // checks running at once, over all organizations
	maxPerTenant = 4  // checks of one organization running at once
)

// checkRuns counts what became of every run that fell due. Outcomes: the four result
// states, "skipped" (the previous run of the check was still going, or it waited past a
// whole interval for a free slot), "locked" (another poller ran it), "lock_error",
// "publish_error", "load_error" and "fault".
var checkRuns = promauto.NewCounterVec(prometheus.CounterOpts{
	Name: "mikrotik_check_runs_total",
	Help: "Service check runs from the server, by outcome.",
}, []string{"outcome"})

// Source lists the enabled checks that run from the server.
type Source interface {
	Checks(ctx context.Context) ([]Check, error)
}

// Sink takes the result of one run.
type Sink interface {
	PublishCheck(ctx context.Context, event bus.CheckResultEvent) error
}

// Locker grants one run of one check to one poller.
type Locker interface {
	Obtain(ctx context.Context, key string, ttl time.Duration) (bool, error)
}

// RedisLock is the lock the device scheduler uses, on the same Redis.
type RedisLock struct{ Client *redislock.Client }

// Obtain reports false, without an error, when another poller holds the key.
func (l RedisLock) Obtain(ctx context.Context, key string, ttl time.Duration) (bool, error) {
	_, err := l.Client.Obtain(ctx, key, ttl, nil)
	if errors.Is(err, redislock.ErrNotObtained) {
		return false, nil
	}
	return err == nil, err
}

// Scheduler runs each check at its own place in its interval. With no checks it is one
// goroutine that rereads the list and nothing else.
type Scheduler struct {
	source Source
	sink   Sink
	lock   Locker
	guard  *Guard
	// Refresh is how often the list of checks is read again.
	Refresh time.Duration

	run   func(context.Context, *Guard, Check, Dialer) Result
	dial  func(*Guard, string, netip.Prefix) Dialer
	count func(outcome string, n int)

	loadError string // read and written by the Run loop only
	mu        sync.Mutex
	logged    map[string]time.Time
}

// say logs a trouble that can recur with every run at most once a minute for each kind.
// The counter carries the rate.
func (s *Scheduler) say(ctx context.Context, kind, message string, args ...any) {
	if ctx.Err() != nil {
		return // stopping, not trouble
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if last, ok := s.logged[kind]; ok && time.Since(last) < time.Minute {
		return
	}
	if s.logged == nil {
		s.logged = map[string]time.Time{}
	}
	s.logged[kind] = time.Now()
	slog.Warn(message, args...)
}

// NewScheduler returns a scheduler that reads the list every minute.
func NewScheduler(source Source, sink Sink, lock Locker, guard *Guard) *Scheduler {
	return &Scheduler{
		source: source, sink: sink, lock: lock, guard: guard, Refresh: time.Minute,
		run: Run, dial: NewNetDialer,
		count: func(outcome string, n int) { checkRuns.WithLabelValues(outcome).Add(float64(n)) },
	}
}

// offset is a check's fixed place inside its interval, so that checks do not all start
// together and every poller agrees on when a check is due.
func offset(id string, interval time.Duration) time.Duration {
	h := fnv.New64a()
	_, _ = h.Write([]byte(id))
	steps := uint64(max(interval/time.Millisecond, 1))
	return time.Duration(h.Sum64()%steps) * time.Millisecond
}

// nextRun is the first instant after `after` at which the check is due.
func nextRun(c Check, after time.Time) time.Time {
	interval, off, now := int64(c.Interval), int64(offset(c.ID, c.Interval)), after.UnixNano()
	due := (now-off)/interval*interval + off
	for due <= now {
		due += interval
	}
	return time.Unix(0, due).UTC()
}

type entry struct {
	check Check
	next  time.Time
}

// Run schedules checks until ctx ends, then waits for the runs in flight.
func (s *Scheduler) Run(ctx context.Context) {
	entries := map[string]*entry{}
	running := map[string]string{} // check ID to organization
	perTenant := map[string]int{}
	done := make(chan string, maxRunning)
	var runs sync.WaitGroup
	defer runs.Wait()

	refresh := time.NewTicker(s.Refresh)
	defer refresh.Stop()
	timer := time.NewTimer(time.Hour)
	defer timer.Stop()

	s.load(ctx, entries)
	for {
		timer.Stop()
		var due <-chan time.Time
		if wake := s.dispatch(ctx, time.Now(), entries, running, perTenant, done, &runs); !wake.IsZero() {
			timer.Reset(time.Until(wake))
			due = timer.C
		}
		select {
		case <-ctx.Done():
			return
		case <-refresh.C:
			s.load(ctx, entries)
		case <-due:
		case id := <-done:
			tenant := running[id]
			delete(running, id)
			if perTenant[tenant]--; perTenant[tenant] <= 0 {
				delete(perTenant, tenant)
			}
		}
	}
}

// load replaces the list. When it cannot be read the last list stays in use.
func (s *Scheduler) load(ctx context.Context, entries map[string]*entry) {
	checks, err := s.source.Checks(ctx)
	if err != nil {
		s.count("load_error", 1)
		// Said once for each different error, not once a minute for as long as it lasts.
		if ctx.Err() == nil && err.Error() != s.loadError {
			s.loadError = err.Error()
			slog.Warn("could not read the service checks; keeping the last list", "error", err)
		}
		return
	}
	s.loadError = ""
	now := time.Now()
	listed := make(map[string]bool, len(checks))
	for _, c := range checks {
		if c.ID == "" || c.TenantID == "" || c.Interval <= 0 {
			continue
		}
		listed[c.ID] = true
		e := entries[c.ID]
		if e == nil || e.check.Interval != c.Interval {
			e = &entry{next: nextRun(c, now)}
			entries[c.ID] = e
		}
		e.check = c
	}
	for id := range entries {
		if !listed[id] {
			delete(entries, id)
		}
	}
}

// dispatch starts what is due and has a free slot, and returns when to look again. A check
// that is due while its last run is still going is skipped and counted. A check that is due
// while every slot is taken waits; the end of any run wakes the loop.
func (s *Scheduler) dispatch(ctx context.Context, now time.Time, entries map[string]*entry,
	running map[string]string, perTenant map[string]int, done chan<- string, runs *sync.WaitGroup) time.Time {
	var due []*entry
	var wake time.Time
	for _, e := range entries {
		if !e.next.After(now) {
			due = append(due, e)
		} else if wake.IsZero() || e.next.Before(wake) {
			wake = e.next
		}
	}
	sort.Slice(due, func(i, j int) bool {
		if !due[i].next.Equal(due[j].next) {
			return due[i].next.Before(due[j].next)
		}
		return due[i].check.ID < due[j].check.ID
	})
	for _, e := range due {
		c := e.check
		following := nextRun(c, now)
		if _, busy := running[c.ID]; busy {
			s.count("skipped", 1)
			e.next = following
		} else if len(running) >= maxRunning || perTenant[c.TenantID] >= maxPerTenant {
			continue
		} else {
			// Run the latest instant that is due. Earlier ones passed while it waited.
			slot := following.Add(-c.Interval)
			if missed := int(slot.Sub(e.next) / c.Interval); missed > 0 {
				s.count("skipped", missed)
			}
			e.next = following
			running[c.ID] = c.TenantID
			perTenant[c.TenantID]++
			runs.Add(1)
			go s.one(ctx, c, slot, done, runs)
		}
		if wake.IsZero() || e.next.Before(wake) {
			wake = e.next
		}
	}
	return wake
}

// one runs a check once if no other poller has taken this instant, and publishes the result.
func (s *Scheduler) one(ctx context.Context, c Check, slot time.Time, done chan<- string, runs *sync.WaitGroup) {
	defer runs.Done()
	defer func() { done <- c.ID }()
	// The key names the instant, which every poller computes alike, so a second poller
	// cannot repeat the run however quickly the first one finished. It expires by itself.
	key := fmt.Sprintf("poll:check:%s:%d", c.ID, slot.UnixMilli())
	obtained, err := s.lock.Obtain(ctx, key, c.Interval)
	if err != nil {
		s.count("lock_error", 1)
		s.say(ctx, "lock", "failed to obtain Redis lock for a check", "check_id", c.ID, "error", err)
		return
	}
	if !obtained {
		s.count("locked", 1)
		return
	}
	result := s.guarded(ctx, c)
	if ctx.Err() != nil {
		return
	}
	publish, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	err = s.sink.PublishCheck(publish, bus.CheckResultEvent{
		CheckID: c.ID, TenantID: c.TenantID, At: slot.UTC().Format(time.RFC3339Nano),
		State: result.State, LatencyMS: result.LatencyMS, LossPct: result.LossPct, Detail: result.Detail,
	})
	if err != nil {
		s.count("publish_error", 1)
		s.say(ctx, "publish", "could not publish a check result", "check_id", c.ID, "error", err)
		return
	}
	s.count(result.State, 1)
}

// guarded runs the check so that a fault in one check cannot take the poller down.
func (s *Scheduler) guarded(ctx context.Context, c Check) (result Result) {
	defer func() {
		if fault := recover(); fault != nil {
			s.count("fault", 1)
			s.say(ctx, "fault", "a check stopped with a fault", "check_id", c.ID, "kind", c.Kind, "fault", fmt.Sprint(fault))
			result = failed(StateError, "The server met a fault while running this check.")
		}
	}()
	// Run ends at the check's own timeout. This is the backstop for a run that does not.
	bounded, cancel := context.WithTimeout(ctx, c.Timeout+2*time.Second)
	defer cancel()
	return s.run(bounded, s.guard, c, s.dial(s.guard, c.TenantID, c.Tunnel))
}
