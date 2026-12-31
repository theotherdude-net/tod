package poller

import (
	"context"
	"os"
	"strconv"
	"sync"
	"testing"
	"time"

	"github.com/bsm/redislock"
	"github.com/redis/go-redis/v9"
	"github.com/stretchr/testify/require"

	"github.com/theotherdude-net/tod/poller/internal/bus"
	"github.com/theotherdude-net/tod/poller/internal/store"
)

// Only the device round trip is simulated. Count acknowledged publications per ID.
type fleetProbe struct {
	mu       sync.Mutex
	counts   map[string]int
	failures int
}

func (p *fleetProbe) Collect(ctx context.Context, dev store.Device, pub *bus.Publisher) error {
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-time.After(100 * time.Millisecond):
	}
	err := pub.PublishStatus(ctx, bus.DeviceStatusEvent{DeviceID: dev.ID, TenantID: dev.TenantID, Status: "online", LastSeen: time.Now().UTC().Format(time.RFC3339Nano)})
	p.mu.Lock()
	defer p.mu.Unlock()
	if err == nil {
		p.counts[dev.ID]++
	} else if ctx.Err() == nil {
		p.failures++
	}
	return err
}

// Run only in a disposable, network-isolated namespace with dedicated loopback services.
func TestFleetSoak(t *testing.T) {
	dsn := os.Getenv("TOD_SOAK_DATABASE")
	if dsn == "" {
		t.Skip("requires isolated scale fixture")
	}
	ctx := t.Context()
	db, err := store.NewDeviceStore(ctx, dsn)
	require.NoError(t, err)
	defer db.Close()
	devices, err := db.FetchDevices(ctx)
	require.NoError(t, err)
	require.Len(t, devices, 1000)
	for _, d := range devices {
		require.Equal(t, "11111111-1111-4111-8111-111111111111", d.TenantID)
		require.Equal(t, "snmp", d.DeviceType)
	}
	r := redis.NewClient(&redis.Options{Addr: "127.0.0.1:6379"})
	defer r.Close()
	pub, err := bus.NewPublisher("nats://127.0.0.1:4222")
	require.NoError(t, err)
	defer pub.Close()
	probe := &fleetProbe{counts: make(map[string]int)}
	s := NewScheduler(db, redislock.New(r), pub, nil, 10*time.Second, time.Second, time.Second, 30*time.Second, 5, time.Second, time.Minute)
	s.RegisterCollector("snmp", probe)
	cycles := 30
	if testing.Short() {
		cycles = 2
	} else if raw := os.Getenv("TOD_SOAK_CYCLES"); raw != "" {
		cycles, err = strconv.Atoi(raw)
		require.NoError(t, err)
		require.Greater(t, cycles, 0)
		require.LessOrEqual(t, cycles, 8640)
	}
	run, cancel := context.WithTimeout(ctx, time.Duration(10*cycles+1)*time.Second)
	defer cancel()
	require.NoError(t, s.Run(run))
	total, low, high := 0, cycles+1, 0
	for _, d := range devices {
		n := probe.counts[d.ID]
		total += n
		low = min(low, n)
		high = max(high, n)
	}
	t.Logf("acknowledged=%d min=%d max=%d failures=%d", total, low, high, probe.failures)
	require.Zero(t, probe.failures)
	keys := make([]string, 0, len(devices))
	for _, d := range devices {
		keys = append(keys, "poll:device:"+d.ID)
	}
	remaining, err := r.Exists(ctx, keys...).Result()
	require.NoError(t, err)
	require.Zero(t, remaining)
	require.GreaterOrEqual(t, low, cycles)
	require.LessOrEqual(t, high, cycles+1)
}
