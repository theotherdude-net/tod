package poller

import (
	"context"
	"errors"
	"fmt"
	"sync"
	"testing"
	"testing/synctest"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	"github.com/theotherdude-net/tod/poller/internal/store"
	"github.com/theotherdude-net/tod/poller/internal/vault"
)

// mockDeviceFetcher implements DeviceFetcher for testing.
type mockDeviceFetcher struct {
	devices []store.Device
	err     error
}

func (m *mockDeviceFetcher) FetchDevices(ctx context.Context) ([]store.Device, error) {
	return m.devices, m.err
}

// newTestScheduler creates a Scheduler with a mock DeviceFetcher for testing.
// Uses nil for locker and publisher since reconcileDevices doesn't use them.
func newTestScheduler(fetcher DeviceFetcher) *Scheduler {
	// Create a minimal credential cache for testing (no transit, no legacy key, no db).
	testCache := vault.NewCredentialCache(64, 5*time.Minute, nil, make([]byte, 32), nil)
	return &Scheduler{
		store:           fetcher,
		locker:          nil,
		publisher:       nil,
		credentialCache: testCache,
		pollInterval:    24 * time.Hour, // Never fires during test
		connTimeout:     time.Second,
		cmdTimeout:      time.Second,
		refreshPeriod:   time.Second,
		maxFailures:     5,
		baseBackoff:     30 * time.Second,
		maxBackoff:      15 * time.Minute,
		activeDevices:   make(map[string]*deviceState),
	}
}

func TestReconcileDevices_StartsNewDevices(t *testing.T) {
	devices := []store.Device{
		{ID: "dev-1", TenantID: "t-1", IPAddress: "192.168.1.1", APISSLPort: 8729},
		{ID: "dev-2", TenantID: "t-1", IPAddress: "192.168.1.2", APISSLPort: 8729},
	}
	fetcher := &mockDeviceFetcher{devices: devices}
	sched := newTestScheduler(fetcher)

	var wg sync.WaitGroup
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	err := sched.reconcileDevices(ctx, &wg)
	require.NoError(t, err)

	sched.mu.Lock()
	assert.Len(t, sched.activeDevices, 2)
	_, hasDev1 := sched.activeDevices["dev-1"]
	_, hasDev2 := sched.activeDevices["dev-2"]
	assert.True(t, hasDev1)
	assert.True(t, hasDev2)
	sched.mu.Unlock()

	// Clean up: cancel context and wait for goroutines
	cancel()
	wg.Wait()
}

func TestReconcileDevices_StopsRemovedDevices(t *testing.T) {
	// Start with one active device
	sched := newTestScheduler(&mockDeviceFetcher{devices: []store.Device{}})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	// Manually add a device to activeDevices to simulate it was previously running
	devCtx, devCancel := context.WithCancel(ctx)
	sched.activeDevices["dev-removed"] = &deviceState{cancel: devCancel}

	var wg sync.WaitGroup
	// FetchDevices returns empty -> dev-removed should be stopped
	err := sched.reconcileDevices(ctx, &wg)
	require.NoError(t, err)

	sched.mu.Lock()
	assert.Len(t, sched.activeDevices, 0)
	sched.mu.Unlock()

	// The removed device's context must have been cancelled.
	select {
	case <-devCtx.Done():
	case <-time.After(time.Second):
		t.Fatal("removed device was not cancelled")
	}

	cancel()
	wg.Wait()
}

func TestReconcileDevices_PreservesExistingDevices(t *testing.T) {
	devices := []store.Device{
		{ID: "dev-existing", TenantID: "t-1", IPAddress: "192.168.1.1", APISSLPort: 8729},
		{ID: "dev-new", TenantID: "t-1", IPAddress: "192.168.1.2", APISSLPort: 8729},
	}
	fetcher := &mockDeviceFetcher{devices: devices}
	sched := newTestScheduler(fetcher)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	// Pre-populate dev-existing as if it was already running
	existingCtx, existingCancel := context.WithCancel(ctx)
	_ = existingCtx
	sched.activeDevices["dev-existing"] = &deviceState{cancel: existingCancel}

	var wg sync.WaitGroup
	err := sched.reconcileDevices(ctx, &wg)
	require.NoError(t, err)

	sched.mu.Lock()
	assert.Len(t, sched.activeDevices, 2)
	// dev-existing should still have its ORIGINAL cancel function (not replaced)
	assert.Equal(t, fmt.Sprintf("%p", existingCancel), fmt.Sprintf("%p", sched.activeDevices["dev-existing"].cancel))
	_, hasNew := sched.activeDevices["dev-new"]
	assert.True(t, hasNew)
	sched.mu.Unlock()

	cancel()
	wg.Wait()
}

func TestReconcileDevices_HandlesEmptyDatabase(t *testing.T) {
	fetcher := &mockDeviceFetcher{devices: []store.Device{}}
	sched := newTestScheduler(fetcher)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	var wg sync.WaitGroup
	err := sched.reconcileDevices(ctx, &wg)
	require.NoError(t, err)

	sched.mu.Lock()
	assert.Len(t, sched.activeDevices, 0)
	sched.mu.Unlock()

	cancel()
	wg.Wait()
}

func TestReconcileDevices_FetchError(t *testing.T) {
	fetcher := &mockDeviceFetcher{err: fmt.Errorf("connection refused")}
	sched := newTestScheduler(fetcher)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	// Pre-populate a device
	devCancel := func() {}
	sched.activeDevices["dev-1"] = &deviceState{cancel: devCancel}

	var wg sync.WaitGroup
	err := sched.reconcileDevices(ctx, &wg)
	assert.Error(t, err)
	assert.Contains(t, err.Error(), "connection refused")

	// Active devices should be unchanged (no side effects on error)
	sched.mu.Lock()
	assert.Len(t, sched.activeDevices, 1)
	sched.mu.Unlock()

	cancel()
	wg.Wait()
}

func TestAdaptiveCadence(t *testing.T) {
	now := time.Unix(1000, 0)
	for _, tt := range []struct {
		profile      string
		normal, fast int
	}{
		{"inherit", 42, 42}, {"real-time", 10, 5}, {"balanced", 20, 5}, {"custom", 37, 5}, {"low-bandwidth", 300, 60},
	} {
		p := store.Polling{Profile: tt.profile, Seconds: 37}
		check := func(failures, want int) {
			assert.Equal(t, time.Duration(want)*time.Second, cadence(p, 42*time.Second, now, failures), tt.profile)
		}
		check(0, tt.normal)
		check(1, tt.fast)
		p.IncidentUntil = now.Add(time.Minute)
		check(0, tt.fast)
		p.BoostUntil = now.Add(time.Minute)
		check(0, 5)
		p.BoostUntil = now
		p.IncidentUntil = now
		check(0, tt.normal)
	}
}

func TestBreakerBackoff(t *testing.T) {
	s := Scheduler{maxFailures: 5, baseBackoff: 30 * time.Second, maxBackoff: 15 * time.Minute}
	for failures, seconds := range map[int]int{0: 0, 4: 0, 5: 30, 6: 60, 7: 120, 8: 240, 9: 480, 10: 900, 100: 900} {
		assert.Equal(t, time.Duration(seconds)*time.Second, s.backoff(failures), "failures=%d", failures)
	}
	s.maxFailures = 2
	assert.Equal(t, 30*time.Second, s.backoff(2))
	assert.Equal(t, time.Minute, s.backoff(3))
	s.maxBackoff = 10 * time.Second
	assert.Equal(t, s.maxBackoff, s.backoff(2))
}

func TestOfflineRetrySchedule(t *testing.T) {
	s := Scheduler{maxFailures: 5, baseBackoff: 30 * time.Second, maxBackoff: 15 * time.Minute}
	for _, profile := range []string{"balanced", "real-time", "low-bandwidth", "custom", "inherit", ""} {
		ds := deviceState{}
		// A device that does not answer is asked again within two minutes, so its return is seen.
		want := []int{0, 30, 60, 120, 120, 120, 120}
		if profile == "balanced" || profile == "real-time" {
			want = []int{0, 30, 30, 30, 120, 120, 120, 120}
		}
		if profile == "low-bandwidth" {
			want = []int{0, 30, 60, 120, 240, 480, 900}
		}
		for i, seconds := range want {
			ds.consecutiveFailures = 4 + i
			assert.Equal(t, time.Duration(seconds)*time.Second, s.retryDelay(&ds, profile, ErrDeviceOffline), "%s failure %d", profile, 4+i)
		}
	}
	// Something answered and refused the login. Asking often would only lock the account.
	for i, seconds := range []int{0, 30, 30, 30, 120, 240, 480, 900} {
		ds := deviceState{consecutiveFailures: 4 + i, splitRetry: i > 1}
		assert.Equal(t, time.Duration(seconds)*time.Second, s.retryDelay(&ds, "balanced", ErrLoginRefused), "refused login, failure %d", 4+i)
	}
	assert.ErrorIs(t, ErrLoginRefused, ErrDeviceOffline)
	ds := deviceState{consecutiveFailures: 6}
	assert.Equal(t, time.Minute, s.retryDelay(&ds, "balanced", errors.New("collection failed")))
	s.maxBackoff = 45 * time.Second
	assert.Equal(t, s.maxBackoff, s.retryDelay(&ds, "balanced", ErrDeviceOffline))
	s.baseBackoff = 0
	assert.Zero(t, s.retryDelay(&ds, "balanced", ErrDeviceOffline))
}

func TestBreakerRetryDeadline(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		for _, interval := range []time.Duration{5 * time.Second, time.Minute} {
			ticker := time.NewTicker(interval)
			for _, delay := range []time.Duration{30 * time.Second, time.Minute} {
				start := time.Now()
				// Fail just after a tick, as a real network call would.
				time.Sleep(100 * time.Millisecond)
				state := deviceState{backoffUntil: time.Now().Add(delay)}
				<-ticker.C
				if state.deferRetry(ticker) {
					<-ticker.C
					ticker.Reset(interval)
				}
				require.Equal(t, max(interval, delay+100*time.Millisecond), time.Since(start))
				require.False(t, state.deferRetry(ticker))
				<-ticker.C
				require.Equal(t, max(interval, delay+100*time.Millisecond)+interval, time.Since(start))
			}
			ticker.Stop()
		}
	})
}
