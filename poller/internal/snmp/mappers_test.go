package snmp

import (
	"encoding/json"
	"math"
	"strconv"
	"testing"

	"github.com/gosnmp/gosnmp"
	"github.com/stretchr/testify/assert"

	"github.com/theotherdude-net/tod/poller/internal/bus"
	"github.com/theotherdude-net/tod/poller/internal/device"
)

func TestMapInterfaceMetrics(t *testing.T) {
	// A partial ifXTable row overrides only the fields it contains.
	tables := map[string]map[string]map[string]gosnmp.SnmpPDU{
		"ifTable": {
			"1": {"ifDescr": {Value: "old"}, "ifOperStatus": {Value: 1}, "ifInOctets": {Value: uint32(7)}, "ifOutOctets": {Value: uint32(8)}},
			"2": {"ifDescr": {Value: "base"}, "ifOperStatus": {Value: 2}},
			"3": {"ifDescr": {Value: "partial"}},
			"4": {"ifOperStatus": {Value: 1}}, // no name
		},
		"ifXTable": {
			"1": {"ifName": {Type: gosnmp.OctetString, Value: []byte("new")}, "ifHCInOctets": {Value: uint64(1 << 33)}},
			"3": {"ifHCOutOctets": {Value: uint64(15)}},
			"5": {"ifName": {Value: "extended"}},
		},
	}
	// A walked ifOperStatus is now also sent as oper_up, so "down" and "not stated" differ.
	up, down := true, false
	assert.ElementsMatch(t, []device.InterfaceStats{
		{Name: "new", Running: true, RxBytes: 1 << 33, TxBytes: 8, Type: "ether", OperUp: &up},
		{Name: "base", Type: "ether", OperUp: &down},
		{Name: "partial", TxBytes: 15, Type: "ether"},
		{Name: "extended", Type: "ether"},
	}, mapInterfaceMetrics(tables))
	assert.Equal(t, []device.InterfaceStats{}, mapInterfaceMetrics(nil))
}

// Link health readings come from whichever columns a profile walks. A column
// that was not walked, or holds no number, is unknown and never zero.
func TestMapInterfaceMetricsLinkHealth(t *testing.T) {
	tables := map[string]map[string]map[string]gosnmp.SnmpPDU{
		"ifTable": {
			"1": {
				"ifDescr": {Value: "full"}, "ifOperStatus": {Value: 1}, "ifSpeed": {Value: uint(4294967295)},
				"ifInErrors": {Value: uint(3)}, "ifOutErrors": {Value: uint(0)},
				"ifInDiscards": {Value: uint32(4)}, "ifOutDiscards": {Value: uint32(5)},
				"ifInUcastPkts": {Value: uint(70)}, "ifOutUcastPkts": {Value: uint(80)},
			},
			"2": {"ifDescr": {Value: "slow"}, "ifOperStatus": {Value: 2}, "ifSpeed": {Value: uint(10000000)}, "ifInErrors": {Value: "many"}},
			"3": {"ifDescr": {Value: "bare"}},
			"4": {"ifDescr": {Value: "saturated"}, "ifSpeed": {Value: uint(4294967295)}},
		},
		"ifXTable": {
			"1": {"ifHighSpeed": {Value: uint(10000)}, "ifHCInUcastPkts": {Value: uint64(1 << 33)}},
			"3": {"ifHighSpeed": {Value: uint(0)}},
		},
	}
	got := map[string]device.InterfaceStats{}
	for _, s := range mapInterfaceMetrics(tables) {
		got[s.Name] = s
	}
	n := func(v int64) *int64 { return &v }
	b := func(v bool) *bool { return &v }
	assert.Equal(t, device.InterfaceStats{
		Name: "full", Running: true, Type: "ether", OperUp: b(true), SpeedMbps: n(10000),
		RxErrors: n(3), TxErrors: n(0), RxDrops: n(4), TxDrops: n(5), RxPackets: n(1 << 33), TxPackets: n(80),
	}, got["full"])
	// ifSpeed is bits per second. A non-numeric counter is unknown.
	assert.Equal(t, device.InterfaceStats{Name: "slow", Type: "ether", OperUp: b(false), SpeedMbps: n(10)}, got["slow"])
	// No status column and a speed of zero say nothing.
	assert.Equal(t, device.InterfaceStats{Name: "bare", Type: "ether"}, got["bare"])
	// ifSpeed at its ceiling means "more than it can say": unknown without ifHighSpeed.
	assert.Equal(t, device.InterfaceStats{Name: "saturated", Type: "ether"}, got["saturated"])
}

func TestMapInterfaceMetricsPacketFallback(t *testing.T) {
	for _, tc := range []struct {
		name string
		high any
		base any
		want *int64
	}{
		{"zero wins", uint64(0), uint32(9), new(int64(0))},
		{"largest", uint64(math.MaxInt64), 7, new(int64(math.MaxInt64))},
		{"overflow", uint64(1) << 63, uint32(12), new(int64(12))},
		{"negative", int64(-1), uint(0), new(int64(0))},
		{"malformed", "1", int(2), new(int64(2))},
		{"unavailable", nil, int64(-1), nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got := mapInterfaceMetrics(map[string]map[string]map[string]gosnmp.SnmpPDU{
				"ifTable":  {"1": {"ifDescr": {Value: "port1"}, "ifInUcastPkts": {Value: tc.base}, "ifOutUcastPkts": {Value: tc.base}}},
				"ifXTable": {"1": {"ifHCInUcastPkts": {Value: tc.high}, "ifHCOutUcastPkts": {Value: tc.high}}},
			})
			if assert.Len(t, got, 1) {
				assert.Equal(t, tc.want, got[0].RxPackets)
				assert.Equal(t, tc.want, got[0].TxPackets)
			}
		})
	}
}

// A profile that walks only the basic columns cannot report errors, drops or packets.
func TestMapInterfaceMetricsWithoutCounterColumnsLeavesCountersUnknown(t *testing.T) {
	tables := map[string]map[string]map[string]gosnmp.SnmpPDU{
		"ifTable": {"1": {
			"ifDescr": {Value: "port1"}, "ifSpeed": {Value: uint(1000000000)}, "ifAdminStatus": {Value: 1},
			"ifOperStatus": {Value: 1}, "ifInOctets": {Value: uint(10)}, "ifOutOctets": {Value: uint(20)},
		}},
		"ifXTable": {"1": {
			"ifName": {Value: "port1"}, "ifHCInOctets": {Value: uint64(10)},
			"ifHCOutOctets": {Value: uint64(20)}, "ifHighSpeed": {Value: uint(1000)},
		}},
	}
	stats := mapInterfaceMetrics(tables)
	if !assert.Len(t, stats, 1) {
		return
	}
	up, speed := true, int64(1000)
	assert.Equal(t, device.InterfaceStats{
		Name: "port1", RxBytes: 10, TxBytes: 20, Running: true, Type: "ether", OperUp: &up, SpeedMbps: &speed,
	}, stats[0])
	sent, err := json.Marshal(stats[0])
	assert.NoError(t, err)
	// What was not read is not sent, so the API stores it as unknown and never as zero.
	assert.JSONEq(t, `{"name":"port1","rx_bytes":10,"tx_bytes":20,"running":true,"type":"ether","oper_up":true,"speed_mbps":1000}`, string(sent))
}

// An older API ignores "uptime". A poll that did not learn the uptime sends no key at all.
func TestInterfacesEventUptimeIsOptional(t *testing.T) {
	event := bus.DeviceMetricsEvent{DeviceID: "d", TenantID: "t", CollectedAt: "2026-12-24T12:00:00Z", Type: "interfaces"}
	without, err := json.Marshal(event)
	assert.NoError(t, err)
	assert.JSONEq(t, `{"device_id":"d","tenant_id":"t","collected_at":"2026-12-24T12:00:00Z","type":"interfaces"}`, string(without))
	event.Uptime = "1d2h3m4s"
	with, err := json.Marshal(event)
	assert.NoError(t, err)
	assert.JSONEq(t, `{"device_id":"d","tenant_id":"t","collected_at":"2026-12-24T12:00:00Z","type":"interfaces","uptime":"1d2h3m4s"}`, string(with))
}

func BenchmarkMapInterfaceMetrics(b *testing.B) {
	benchmarkMapInterfaceMetrics(b, false)
}

func BenchmarkMapInterfaceMetricsWithCounters(b *testing.B) {
	benchmarkMapInterfaceMetrics(b, true)
}

func benchmarkMapInterfaceMetrics(b *testing.B, counters bool) {
	tables := map[string]map[string]map[string]gosnmp.SnmpPDU{"ifTable": {}, "ifXTable": {}}
	for i := range 256 {
		idx := strconv.Itoa(i)
		tables["ifTable"][idx] = map[string]gosnmp.SnmpPDU{
			"ifDescr":      {Type: gosnmp.OctetString, Value: []byte("interface " + idx)},
			"ifOperStatus": {Value: 1},
			"ifInOctets":   {Value: uint32(i)},
			"ifOutOctets":  {Value: uint32(i)},
		}
		tables["ifXTable"][idx] = map[string]gosnmp.SnmpPDU{
			"ifName":        {Type: gosnmp.OctetString, Value: []byte("eth" + idx)},
			"ifHCInOctets":  {Value: uint64(i)},
			"ifHCOutOctets": {Value: uint64(i)},
		}
		if counters {
			cols, ext := tables["ifTable"][idx], tables["ifXTable"][idx]
			cols["ifSpeed"] = gosnmp.SnmpPDU{Value: uint(1_000_000_000)}
			cols["ifAdminStatus"] = gosnmp.SnmpPDU{Value: 1}
			ext["ifHighSpeed"] = gosnmp.SnmpPDU{Value: uint(1_000)}
			for _, key := range []string{"ifInUcastPkts", "ifOutUcastPkts", "ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards"} {
				cols[key] = gosnmp.SnmpPDU{Value: uint32(i)}
			}
			ext["ifHCInUcastPkts"] = gosnmp.SnmpPDU{Value: uint64(i)}
			ext["ifHCOutUcastPkts"] = gosnmp.SnmpPDU{Value: uint64(i)}
		}
	}
	b.ReportAllocs()
	for b.Loop() {
		mapInterfaceMetrics(tables)
	}
}

func TestProcessorTableAverage(t *testing.T) {
	rows := map[string]map[string]map[string]gosnmp.SnmpPDU{
		"hrProcessorTable": {
			"1": {"hrProcessorLoad": {Value: 0}},
			"2": {"hrProcessorLoad": {Value: 25}},
			"3": {"hrProcessorLoad": {Value: 120}},
			"4": {},
		},
	}
	idle := map[string]gosnmp.SnmpPDU{"ssCpuIdle": {Value: 80}}
	assert.Equal(t, "13", mapHealthMetrics(idle, rows).CPULoad)
	assert.Equal(t, "20", mapHealthMetrics(idle, nil).CPULoad)
	assert.Empty(t, mapHealthMetrics(nil, nil).CPULoad)
}
