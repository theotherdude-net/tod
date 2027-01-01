package poller

import (
	"context"
	"errors"
	"testing"

	"github.com/stretchr/testify/require"
	"github.com/theotherdude-net/tod/poller/internal/store"
)

func TestBackupSkipsStaleSSHCredentials(t *testing.T) {
	ctx := context.Background()
	state := &backupDeviceState{}
	bs := &BackupScheduler{devices: fakeDeviceGetter{err: errors.New("unavailable")}}
	old := store.Device{ID: "router", TenantID: "east", DeviceType: "routeros"}
	stale := bs.refreshDevice(ctx, old, state)
	require.True(t, state.refreshFailed)
	bs.executeBackupTick(ctx, stale, state)
	require.Equal(t, "skipped_refresh", state.lastStatus)
	bs.devices = fakeDeviceGetter{dev: old}
	bs.refreshDevice(ctx, stale, state)
	require.False(t, state.refreshFailed)
}
