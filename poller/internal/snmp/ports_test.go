package snmp

import (
	"github.com/stretchr/testify/require"
	"github.com/theotherdude-net/tod/poller/internal/ifmib"
	"testing"
)

func TestSupplementalPorts(t *testing.T) {
	p, err := compileProfileData([]byte(`{"supplemental_ports":{"eth0":1,"eth1":2}}`))
	require.NoError(t, err)
	rows := []ifmib.Interface{{Name: "eth0", Unique: true, Bits: 64, Rx: 1 << 38}, {Name: "eth1", Unique: true, Bits: 0}, {Name: "lo", Unique: true, Bits: 64}}
	stats := portStats(rows, p.SupplementalPorts)
	require.Len(t, stats, 1)
	require.Equal(t, int64(1<<38), stats[0].RxBytes)
	require.Zero(t, stats[0].TxBytes)
	rows[0].Unique = false
	require.Empty(t, portStats(rows, p.SupplementalPorts))
	_, err = compileProfileData([]byte(`{"supplemental_ports":{"eth0":1,"eth1":1}}`))
	require.Error(t, err)
	_, err = compileProfileData([]byte(`{"supplemental_ports":{"wlan1":0,"vlan20":0}}`))
	require.NoError(t, err)
}
