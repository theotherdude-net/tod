package bus

import (
	"encoding/json"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"github.com/theotherdude-net/tod/poller/internal/store"
)

func TestBackupRequestChecksDeviceOrganizationBeforeLock(t *testing.T) {
	nc, cleanup := startTestNATS(t)
	defer cleanup()
	ds := &mockDeviceStore{device: store.Device{ID: "edge", TenantID: "east"}}
	br := NewBackupResponder(nc, ds, &mockBackupExecutor{hash: "unused"}, &mockLocker{obtained: true}, time.Second)
	require.NoError(t, br.Subscribe())
	defer br.Stop()
	payload, err := json.Marshal(BackupTriggerRequest{DeviceID: "edge", TenantID: "west"})
	require.NoError(t, err)
	reply, err := nc.Request("config.backup.trigger", payload, 2*time.Second)
	require.NoError(t, err)
	var result BackupTriggerResponse
	require.NoError(t, json.Unmarshal(reply.Data, &result))
	require.Equal(t, "failed", result.Status)
	require.NotContains(t, string(reply.Data), "east")
}
