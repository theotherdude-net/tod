package poller

import (
	"context"
	"errors"
	"fmt"
	"hash/fnv"
	"log/slog"
	"sync"
	"sync/atomic"
	"time"

	"github.com/bsm/redislock"

	"github.com/theotherdude-net/tod/poller/internal/bus"
	"github.com/theotherdude-net/tod/poller/internal/observability"
	"github.com/theotherdude-net/tod/poller/internal/store"
	"github.com/theotherdude-net/tod/poller/internal/vault"
)

// deviceState tracks per-device circuit breaker and lifecycle state.
type deviceState struct {
	// Reconciliation publishes immutable rows. The loop owns the counters below.
	latest              atomic.Pointer[store.Device]
	changed             chan struct{}
	cancel              context.CancelFunc
	consecutiveFailures int
	backoffUntil        time.Time
	splitRetry          bool

	// consecutiveSkips counts poll ticks skipped because the per-device lock
	// was held elsewhere. A skip is normal for one tick in a multi-replica
	// deployment; a device that skips every tick is not being polled at all,
	// and that needs to be visible without turning on debug logging.
	consecutiveSkips int
}

// skipsBeforeWarning is how many consecutive skipped ticks it takes before the
// skip is reported at WARN. Two replicas can legitimately race for a tick or
// two; nothing legitimate skips this many in a row.
const skipsBeforeWarning = 5

// Scheduler manages the lifecycle of per-device polling goroutines.
//
// It periodically re-queries the database to discover new devices (starting goroutines)
// and detect removed devices (stopping goroutines). Each device has exactly one
// polling goroutine running at a time.
//
// Circuit breaker: after consecutive connection failures, a device enters exponential
// backoff. The device loop skips poll ticks during backoff. On successful poll, the
// circuit breaker resets and the device resumes normal polling.
type Scheduler struct {
	store           DeviceFetcher
	locker          *redislock.Client
	publisher       *bus.Publisher
	credentialCache *vault.CredentialCache
	pollInterval    time.Duration
	connTimeout     time.Duration
	cmdTimeout      time.Duration
	refreshPeriod   time.Duration

	// Circuit breaker configuration.
	maxFailures int
	baseBackoff time.Duration
	maxBackoff  time.Duration

	// collectors maps device type name to its Collector implementation.
	// "routeros" -> RouterOSCollector, "snmp" -> SNMPCollector (future).
	collectors map[string]Collector

	// activeDevices maps device ID to per-device state.
	mu            sync.Mutex
	activeDevices map[string]*deviceState
}

// NewScheduler creates a Scheduler with the provided dependencies.
func NewScheduler(
	store DeviceFetcher,
	locker *redislock.Client,
	publisher *bus.Publisher,
	credentialCache *vault.CredentialCache,
	pollInterval time.Duration,
	connTimeout time.Duration,
	cmdTimeout time.Duration,
	refreshPeriod time.Duration,
	maxFailures int,
	baseBackoff time.Duration,
	maxBackoff time.Duration,
) *Scheduler {
	s := &Scheduler{
		store:           store,
		locker:          locker,
		publisher:       publisher,
		credentialCache: credentialCache,
		pollInterval:    pollInterval,
		connTimeout:     connTimeout,
		cmdTimeout:      cmdTimeout,
		refreshPeriod:   refreshPeriod,
		maxFailures:     maxFailures,
		baseBackoff:     baseBackoff,
		maxBackoff:      maxBackoff,
		collectors:      make(map[string]Collector),
		activeDevices:   make(map[string]*deviceState),
	}

	// Register built-in collectors.
	s.collectors["routeros"] = NewRouterOSCollector(credentialCache, connTimeout, cmdTimeout)

	return s
}

// EnableRouterOSConnectionReuse turns on connection reuse in the built-in
// RouterOS collector. Call it before Run.
func (s *Scheduler) EnableRouterOSConnectionReuse() {
	if c, ok := s.collectors["routeros"].(*RouterOSCollector); ok {
		c.EnableConnectionReuse()
	}
}

// RegisterCollector adds a named Collector to the scheduler's dispatch map.
// This allows external packages (e.g., SNMP) to register collectors without
// modifying NewScheduler's parameter list.
func (s *Scheduler) RegisterCollector(name string, c Collector) {
	s.collectors[name] = c
}

// Run is the main scheduler loop. It:
//  1. Fetches devices from the database.
//  2. Starts goroutines for newly-discovered devices.
//  3. Stops goroutines for devices no longer in the database.
//  4. Sleeps for refreshPeriod, then repeats.
//  5. Cancels all goroutines when ctx is cancelled (graceful shutdown).
//
// Run blocks until ctx is cancelled, then waits for all goroutines to finish.
func (s *Scheduler) Run(ctx context.Context) error {
	var wg sync.WaitGroup

	defer func() {
		// On shutdown, cancel all active device goroutines and wait for them.
		s.mu.Lock()
		for id, ds := range s.activeDevices {
			slog.Info("stopping device goroutine", "device_id", id)
			ds.cancel()
		}
		s.mu.Unlock()
		wg.Wait()
		slog.Info("scheduler shutdown complete")
	}()

	for {
		if err := s.reconcileDevices(ctx, &wg); err != nil {
			slog.Error("device reconciliation failed", "error", err)
			// Continue — a transient DB error should not crash the scheduler.
		}

		select {
		case <-ctx.Done():
			slog.Info("scheduler context cancelled — shutting down")
			return nil
		case <-time.After(s.refreshPeriod):
			// Next reconciliation cycle.
		}
	}
}

// reconcileDevices fetches the current device list from the DB and starts/stops
// goroutines as needed to keep the active set in sync.
func (s *Scheduler) reconcileDevices(ctx context.Context, wg *sync.WaitGroup) error {
	devices, err := s.store.FetchDevices(ctx)
	if err != nil {
		return err
	}

	// Build a set of current device IDs for quick lookup.
	currentIDs := make(map[string]struct{}, len(devices))
	for _, d := range devices {
		currentIDs[d.ID] = struct{}{}
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	// Refresh existing loops without resetting their timer, lock or backoff.
	for _, dev := range devices {
		if ds, active := s.activeDevices[dev.ID]; active {
			previous := ds.latest.Swap(&dev)
			if previous != nil && previous.Polling != dev.Polling {
				select {
				case ds.changed <- struct{}{}:
				default:
				}
			}
		} else {
			devCtx, cancel := context.WithCancel(ctx)
			ds := &deviceState{cancel: cancel, changed: make(chan struct{}, 1)}
			ds.latest.Store(&dev)
			s.activeDevices[dev.ID] = ds

			wg.Add(1)
			go func() {
				defer wg.Done()
				s.runDeviceLoop(devCtx, dev, ds)
			}()

			slog.Info("started polling goroutine", "device_id", dev.ID, "ip", dev.IPAddress)
		}
	}

	// Stop goroutines for devices that are no longer in the database.
	for id, ds := range s.activeDevices {
		if _, exists := currentIDs[id]; !exists {
			slog.Info("stopping goroutine for removed device", "device_id", id)
			ds.cancel()
			delete(s.activeDevices, id)
			for _, c := range s.collectors {
				if f, ok := c.(interface{ Forget(string) }); ok {
					f.Forget(id)
				}
			}
		}
	}

	// Update Prometheus gauge with current active device count.
	observability.DevicesActive.Set(float64(len(s.activeDevices)))

	slog.Debug("device reconciliation complete",
		"total_devices", len(devices),
		"active_goroutines", len(s.activeDevices),
	)

	return nil
}

// runDeviceLoop is the per-device polling loop. It ticks at pollInterval and
// dispatches to the appropriate Collector synchronously on each tick (not in a
// sub-goroutine, to avoid unbounded goroutine growth if polls are slow).
//
// Circuit breaker: when consecutive failures reach maxFailures, the device enters
// exponential backoff. Poll ticks during backoff are skipped. On success, the
// circuit breaker resets.
func (s *Scheduler) runDeviceLoop(ctx context.Context, dev store.Device, ds *deviceState) {
	// Spread the first poll across one interval, with the same offset for a
	// given device on every replica. Subsequent ticks keep the usual period.
	h := fnv.New32a()
	_, _ = h.Write([]byte(dev.ID))
	interval := cadence(dev.Polling, s.pollInterval, time.Now(), 0)
	var boardDue, inventoryDue time.Time
	successes := 0
	spread := func(d time.Duration) time.Duration {
		return time.Duration(float64(d)*(float64(h.Sum32())/(1<<32))) + time.Nanosecond
	}
	first := spread(interval)
	ticker := time.NewTicker(first)
	resetAfterTick := true
	defer ticker.Stop()

	slog.Debug("device poll loop started", "device_id", dev.ID, "poll_interval", s.pollInterval)

	for {
		select {
		case <-ctx.Done():
			slog.Debug("device poll loop stopping", "device_id", dev.ID)
			return

		case <-ds.changed:
			dev = *ds.latest.Load()
			next := cadence(dev.Polling, s.pollInterval, time.Now(), ds.consecutiveFailures)
			if next != interval {
				interval = next
				ticker.Reset(spread(interval))
				resetAfterTick = true
			}
			continue
		case <-ticker.C:
			if resetAfterTick {
				ticker.Reset(interval)
				resetAfterTick = false
			}
			// Circuit breaker: skip poll if device is in backoff period.
			if ds.deferRetry(ticker) {
				resetAfterTick = true
				slog.Debug("circuit breaker: skipping poll (in backoff)",
					"device_id", dev.ID,
					"backoff_until", ds.backoffUntil.Format(time.RFC3339),
					"consecutive_failures", ds.consecutiveFailures,
				)
				observability.CircuitBreakerSkips.Inc()
				continue
			}

			// Use one coherent snapshot for dispatch and collection.
			if current := ds.latest.Load(); current != nil {
				dev = *current
			}

			// Look up collector for this device type.
			deviceType := dev.DeviceType
			if deviceType == "" {
				deviceType = "routeros" // backward compat default
			}

			collector, ok := s.collectors[deviceType]
			if !ok {
				slog.Error("no collector registered for device type",
					"device_id", dev.ID,
					"device_type", deviceType,
				)
				return // skip this device -- no collector available
			}

			// Acquire per-device distributed lock. Prevents duplicate polls across pods.
			// This protects ALL collector types (RouterOS and SNMP) uniformly.
			lockKey := fmt.Sprintf("poll:device:%s", dev.ID)
			lockTTL := max(interval, s.pollInterval) + s.connTimeout + 15*time.Second
			lock, lockErr := s.locker.Obtain(ctx, lockKey, lockTTL, nil)
			if lockErr == redislock.ErrNotObtained {
				ds.consecutiveSkips++
				slog.Debug("skipping poll — lock held by another pod", "device_id", dev.ID)
				// The pod that holds the lock keeps its own connection.
				if f, ok := collector.(interface{ Forget(string) }); ok {
					f.Forget(dev.ID)
				}
				// A device that skips every tick is silently unmonitored. Debug alone
				// hid exactly that for four releases, so say it at WARN once.
				if ds.consecutiveSkips == skipsBeforeWarning {
					slog.Warn("device has skipped every poll — it is not being monitored",
						"device_id", dev.ID,
						"ip", dev.IPAddress,
						"consecutive_skips", ds.consecutiveSkips,
					)
				}
				observability.PollTotal.WithLabelValues("skipped").Inc()
				observability.RedisLockTotal.WithLabelValues("not_obtained").Inc()
				continue
			}
			ds.consecutiveSkips = 0
			if lockErr != nil {
				if ctx.Err() != nil {
					return
				}
				slog.Error("failed to obtain Redis lock", "device_id", dev.ID, "error", lockErr)
				observability.RedisLockTotal.WithLabelValues("error").Inc()
				continue
			}
			observability.RedisLockTotal.WithLabelValues("obtained").Inc()

			now := time.Now()
			adaptive := dev.Polling.Profile != "" && dev.Polling.Profile != "inherit"
			quiet := adaptive && successes >= 3 && !now.Before(dev.Polling.BoostUntil) && !now.Before(dev.Polling.IncidentUntil)
			dev.SkipInventory = quiet && now.Before(inventoryDue)
			dev.SkipBoard = quiet && now.Before(boardDue)
			err := collector.Collect(ctx, dev, s.publisher)

			// A cancelled poll must still relinquish its lease before a replacement starts.
			cleanup, cancel := context.WithTimeout(context.WithoutCancel(ctx), 2*time.Second)
			releaseErr := lock.Release(cleanup)
			cancel()
			if releaseErr != nil && releaseErr != redislock.ErrLockNotHeld {
				slog.Warn("failed to release Redis lock", "device_id", dev.ID, "error", releaseErr)
			}

			if ctx.Err() != nil {
				return
			}
			if errors.Is(err, ErrCertificateChanged) {
				// Refused, reported and logged by the worker. Not a failure
				// to reach the device, so the breaker is left as it is.
				continue
			}
			if err != nil {
				successes = 0
				ds.consecutiveFailures++

				if backoff := s.retryDelay(ds, dev.Polling.Profile, err); backoff > 0 {
					ds.backoffUntil = time.Now().Add(backoff)
					slog.Warn("circuit breaker: device entering backoff",
						"device_id", dev.ID,
						"ip", dev.IPAddress,
						"consecutive_failures", ds.consecutiveFailures,
						"backoff_duration", backoff,
						"backoff_until", ds.backoffUntil.Format(time.RFC3339),
					)
				}

				// Only log as error if it's not a device-offline situation.
				if !errors.Is(err, ErrDeviceOffline) {
					slog.Error("poll cycle failed",
						"device_id", dev.ID,
						"ip", dev.IPAddress,
						"error", err,
					)
				}
			} else {
				successes++
				if !dev.SkipInventory {
					inventoryDue = now.Add(5 * time.Minute)
				}
				if !dev.SkipBoard {
					boardDue = now.Add(6 * time.Hour)
				}
				// Success — reset circuit breaker if it was tripped.
				if ds.consecutiveFailures > 0 {
					slog.Info("circuit breaker: device recovered",
						"device_id", dev.ID,
						"ip", dev.IPAddress,
						"previous_failures", ds.consecutiveFailures,
					)
					observability.CircuitBreakerResets.Inc()
					ds.consecutiveFailures = 0
					ds.splitRetry = false
					ds.backoffUntil = time.Time{}
				}
			}
			if next := cadence(dev.Polling, s.pollInterval, time.Now(), ds.consecutiveFailures); next != interval {
				interval = next
				ticker.Reset(interval)
			}
		}
	}
}

// Only defer an otherwise eligible tick. A slower profile keeps its minimum
// interval, while a fast profile wakes at the deadline instead of rounding up.
func (ds *deviceState) deferRetry(ticker *time.Ticker) bool {
	if remaining := time.Until(ds.backoffUntil); remaining > 0 {
		ticker.Reset(remaining)
		return true
	}
	return false
}

// A manual investigation overrides the WAN cap. The breaker still takes precedence.
func cadence(p store.Polling, fallback time.Duration, now time.Time, failures int) time.Duration {
	if now.Before(p.BoostUntil) {
		return 5 * time.Second
	}
	fast := failures > 0 || now.Before(p.IncidentUntil)
	switch p.Profile {
	case "low-bandwidth":
		if fast {
			return time.Minute
		}
		return 5 * time.Minute
	case "real-time", "balanced", "custom":
		if fast {
			return 5 * time.Second
		}
		if p.Profile == "real-time" {
			return 10 * time.Second
		}
		if p.Profile == "balanced" {
			return 20 * time.Second
		}
		if p.Seconds >= 10 && p.Seconds <= 300 {
			return time.Duration(p.Seconds) * time.Second
		}
	}
	return fallback
}

// maxUnreachable is the longest pause for a device that does not answer. An outage
// ends without notice, and asking costs one connection attempt.
const maxUnreachable = 2 * time.Minute

// Split the first doubled pause once for fast adaptive profiles. Count the
// extra attempt in diagnostics, but keep later backoff steps on the same ladder.
func (s *Scheduler) retryDelay(ds *deviceState, profile string, err error) time.Duration {
	failures := ds.consecutiveFailures
	if failures-s.maxFailures == 1 && (profile == "balanced" || profile == "real-time") &&
		errors.Is(err, ErrDeviceOffline) && s.baseBackoff > 0 && s.baseBackoff <= s.maxBackoff/2 {
		ds.splitRetry = true
	}
	if ds.splitRetry {
		if failures-s.maxFailures <= 2 {
			return s.baseBackoff
		}
		failures--
	}
	delay := s.backoff(failures)
	// A refused login keeps the long pauses, and so does a link that must be spared.
	if errors.Is(err, ErrDeviceOffline) && !errors.Is(err, ErrLoginRefused) && profile != "low-bandwidth" {
		return min(delay, maxUnreachable)
	}
	return delay
}

// The threshold opens the breaker. Only failed retries double the delay.
func (s *Scheduler) backoff(failures int) time.Duration {
	if failures < s.maxFailures || s.baseBackoff <= 0 {
		return 0
	}
	delay := s.baseBackoff
	for retries := failures - s.maxFailures; retries > 0; retries-- {
		if delay > s.maxBackoff/2 {
			return s.maxBackoff
		}
		delay *= 2
	}
	return min(delay, s.maxBackoff)
}
