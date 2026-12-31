package snmp

import (
	"context"
	"math"
	"time"

	"github.com/gosnmp/gosnmp"
	"github.com/theotherdude-net/tod/poller/internal/device"
	"github.com/theotherdude-net/tod/poller/internal/ifmib"
)

// Resolve names every cycle because ifIndex can change across reboots.
func readPorts(ctx context.Context, g *gosnmp.GoSNMP, ports map[string]int, timeout time.Duration) ([]device.InterfaceStats, error) {
	walkCtx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	rows, err := ifmib.Read(walkCtx, g, false)
	if err != nil {
		return nil, err
	}
	return portStats(rows, ports), nil
}
func portStats(rows []ifmib.Interface, ports map[string]int) []device.InterfaceStats {
	var stats []device.InterfaceStats
	for _, r := range rows {
		if _, ok := ports[r.Name]; !ok || !r.Unique || r.Bits == 0 || r.Rx > math.MaxInt64 || r.Tx > math.MaxInt64 {
			continue
		}
		stats = append(stats, device.InterfaceStats{Name: r.Name, RxBytes: int64(r.Rx), TxBytes: int64(r.Tx)})
	}
	return stats
}
