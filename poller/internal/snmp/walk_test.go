package snmp

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gosnmp/gosnmp"
	"github.com/stretchr/testify/assert"

	"github.com/theotherdude-net/tod/poller/internal/device"
)

// agent is an SNMP agent on loopback that answers GetNext and GetBulk from a fixed MIB.
type agent struct {
	mib []gosnmp.SnmpPDU // ascending by OID

	mu       sync.Mutex
	requests int
	varbinds int
}

func arcs(oid string) []int {
	parts := strings.Split(strings.TrimPrefix(oid, "."), ".")
	out := make([]int, len(parts))
	for i, p := range parts {
		out[i], _ = strconv.Atoi(p)
	}
	return out
}

// after returns up to n objects that follow oid, then the end-of-MIB marker.
func (a *agent) after(oid string, n int) []gosnmp.SnmpPDU {
	at := arcs(oid)
	start := slices.IndexFunc(a.mib, func(p gosnmp.SnmpPDU) bool { return slices.Compare(arcs(p.Name), at) > 0 })
	if start < 0 {
		return []gosnmp.SnmpPDU{{Name: oid, Type: gosnmp.EndOfMibView}}
	}
	return a.mib[start:min(start+n, len(a.mib))]
}

func (a *agent) counted() (requests, varbinds int) {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.requests, a.varbinds
}

// startAgent serves the MIB until the test ends and returns a connected client for it.
func startAgent(t *testing.T, version gosnmp.SnmpVersion, mib []gosnmp.SnmpPDU) (*agent, *gosnmp.GoSNMP) {
	t.Helper()
	conn, err := net.ListenPacket("udp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { conn.Close() })
	slices.SortFunc(mib, func(x, y gosnmp.SnmpPDU) int { return slices.Compare(arcs(x.Name), arcs(y.Name)) })
	a := &agent{mib: mib}
	go func() {
		decoder := &gosnmp.GoSNMP{Version: version, Community: "public"}
		buf := make([]byte, 65535)
		for {
			n, from, err := conn.ReadFrom(buf)
			if err != nil {
				return
			}
			request, err := decoder.SnmpDecodePacket(buf[:n])
			if err != nil {
				continue
			}
			repeat := 1
			if request.PDUType == gosnmp.GetBulkRequest {
				repeat = int(request.MaxRepetitions)
			}
			var answer []gosnmp.SnmpPDU
			for _, v := range request.Variables {
				answer = append(answer, a.after(v.Name, repeat)...)
			}
			a.mu.Lock()
			a.requests++
			a.varbinds += len(answer)
			a.mu.Unlock()
			reply := &gosnmp.SnmpPacket{
				Version: request.Version, Community: request.Community, PDUType: gosnmp.GetResponse,
				RequestID: request.RequestID, Variables: answer,
			}
			if data, err := reply.MarshalMsg(); err == nil {
				_, _ = conn.WriteTo(data, from)
			}
		}
	}()
	client := &gosnmp.GoSNMP{
		Target: "127.0.0.1", Port: uint16(conn.LocalAddr().(*net.UDPAddr).Port), Transport: "udp",
		Version: version, Community: "public", Timeout: 2 * time.Second, MaxRepetitions: 10,
	}
	if err := client.Connect(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { client.Conn.Close() })
	return a, client
}

const (
	ifEntry  = ".1.3.6.1.2.1.2.2.1"
	ifXEntry = ".1.3.6.1.2.1.31.1.1.1"
)

// reading is the value the simulated device states for one column of one interface.
func reading(column, port int) uint { return uint(column*1000 + port) }

// interfacesMIB is every column of ifTable and, when wide, ifXTable for a number of
// ports, as a device sends them, followed by one object of the next MIB group.
func interfacesMIB(ports int, wide bool) []gosnmp.SnmpPDU {
	mib := []gosnmp.SnmpPDU{{Name: ".1.3.6.1.2.1.4.1.0", Type: gosnmp.Integer, Value: 1}}
	for port := 1; port <= ports; port++ {
		for column := 1; column <= 22; column++ {
			pdu := gosnmp.SnmpPDU{Name: fmt.Sprintf("%s.%d.%d", ifEntry, column, port), Type: gosnmp.Counter32, Value: reading(column, port)}
			switch column {
			case 1, 3, 4, 7, 8: // ifIndex, ifType, ifMtu, ifAdminStatus, ifOperStatus
				pdu.Type, pdu.Value = gosnmp.Integer, 1
			case 2, 6: // ifDescr, ifPhysAddress
				pdu.Type, pdu.Value = gosnmp.OctetString, []byte(fmt.Sprintf("port%d", port))
			case 5, 21: // ifSpeed, ifOutQLen
				pdu.Type, pdu.Value = gosnmp.Gauge32, uint(100_000_000)
			case 9: // ifLastChange
				pdu.Type, pdu.Value = gosnmp.TimeTicks, uint32(1)
			case 22: // ifSpecific
				pdu.Type, pdu.Value = gosnmp.ObjectIdentifier, ".0.0"
			}
			mib = append(mib, pdu)
		}
		for column := 1; wide && column <= 19; column++ {
			pdu := gosnmp.SnmpPDU{Name: fmt.Sprintf("%s.%d.%d", ifXEntry, column, port), Type: gosnmp.Counter64, Value: uint64(1<<33) + uint64(reading(column, port))}
			switch column {
			case 1, 18: // ifName, ifAlias
				pdu.Type, pdu.Value = gosnmp.OctetString, []byte(fmt.Sprintf("port%d", port))
			case 2, 3, 4, 5: // 32-bit multicast and broadcast packets
				pdu.Type, pdu.Value = gosnmp.Counter32, reading(column, port)
			case 14, 16, 17: // ifLinkUpDownTrapEnable, ifPromiscuousMode, ifConnectorPresent
				pdu.Type, pdu.Value = gosnmp.Integer, 1
			case 15: // ifHighSpeed
				pdu.Type, pdu.Value = gosnmp.Gauge32, uint(100)
			case 19: // ifCounterDiscontinuityTime
				pdu.Type, pdu.Value = gosnmp.TimeTicks, uint32(1)
			}
			mib = append(mib, pdu)
		}
	}
	return mib
}

// linkColumns are the columns the built-in interface group gained for link health.
var linkColumns = []string{
	"ifInUcastPkts", "ifInDiscards", "ifInErrors", "ifOutUcastPkts", "ifOutDiscards", "ifOutErrors",
	"ifHCInUcastPkts", "ifHCOutUcastPkts",
}

// builtInTables is the built-in interface group, with or without the link health columns.
func builtInTables(t *testing.T, withLinkColumns bool) []TableOID {
	t.Helper()
	group, err := os.ReadFile("testdata/builtin-interfaces.json")
	if err != nil {
		t.Fatal(err)
	}
	profile, err := compileProfileData([]byte(`{"version":1,"poll_groups":{"interfaces":` + string(group) + `}}`))
	if err != nil {
		t.Fatal(err)
	}
	tables := profile.PollGroups["interfaces"].Tables
	found := 0
	for i, table := range tables {
		tables[i].Columns = slices.DeleteFunc(table.Columns, func(c ColumnOID) bool {
			link := slices.Contains(linkColumns, c.Name)
			if link {
				found++
				// A counter type would send the column through the poller's own delta state.
				assert.NotContains(t, []string{"counter32", "counter64"}, c.Type, c.Name)
			}
			return link && !withLinkColumns
		})
	}
	assert.Equal(t, len(linkColumns), found, "link health columns in the built-in group")
	return tables
}

func walkInterfaces(t *testing.T, client *gosnmp.GoSNMP, tables []TableOID) map[string]device.InterfaceStats {
	t.Helper()
	results := map[string]map[string]map[string]gosnmp.SnmpPDU{}
	for _, table := range tables {
		rows, err := walkTable(context.Background(), client, table, 5*time.Second)
		if err != nil {
			t.Fatal(err)
		}
		results[table.Name] = rows
	}
	stats := map[string]device.InterfaceStats{}
	for _, s := range mapInterfaceMetrics(results) {
		stats[s.Name] = s
	}
	return stats
}

func TestWalkOfTheBuiltInInterfaceGroupReadsLinkHealthAtNoExtraRequest(t *testing.T) {
	const ports = 3
	n := func(v uint64) *int64 { i := int64(v); return &i }
	up := true

	before, client := startAgent(t, gosnmp.Version2c, interfacesMIB(ports, true))
	old := walkInterfaces(t, client, builtInTables(t, false))
	after, client := startAgent(t, gosnmp.Version2c, interfacesMIB(ports, true))
	got := walkInterfaces(t, client, builtInTables(t, true))

	assert.Len(t, got, ports)
	for port := 1; port <= ports; port++ {
		name := fmt.Sprintf("port%d", port)
		want := device.InterfaceStats{
			Name: name, Type: "ether", Running: true, OperUp: &up, SpeedMbps: n(100),
			RxBytes: int64(1<<33) + int64(reading(6, port)), TxBytes: int64(1<<33) + int64(reading(10, port)),
		}
		// Without the columns in the profile the device still sends them, and they are dropped.
		assert.Equal(t, want, old[name])
		want.RxDrops, want.RxErrors = n(uint64(reading(13, port))), n(uint64(reading(14, port)))
		want.TxDrops, want.TxErrors = n(uint64(reading(19, port))), n(uint64(reading(20, port)))
		want.RxPackets, want.TxPackets = n(1<<33+uint64(reading(7, port))), n(1<<33+uint64(reading(11, port)))
		assert.Equal(t, want, got[name])
		// The readings travel as optional keys, so the API stores each one.
		sent, err := json.Marshal(got[name])
		assert.NoError(t, err)
		for _, key := range []string{"rx_errors", "tx_errors", "rx_drops", "tx_drops", "rx_packets", "tx_packets"} {
			assert.Contains(t, string(sent), `"`+key+`":`)
		}
	}

	// A table is walked whole whatever columns the profile names: the same requests and
	// the same objects cross the network before and after.
	requestsBefore, varbindsBefore := before.counted()
	requestsAfter, varbindsAfter := after.counted()
	t.Logf("%d ports: %d requests and %d objects before, %d and %d after", ports, requestsBefore, varbindsBefore, requestsAfter, varbindsAfter)
	assert.Positive(t, requestsBefore)
	assert.Equal(t, [2]int{requestsBefore, varbindsBefore}, [2]int{requestsAfter, varbindsAfter})
}

// SNMP v1 has no 64-bit counters and no ifXTable on many devices: the 32-bit packet
// counters of ifTable stand in.
func TestWalkOverVersion1ReadsThe32BitPacketCounters(t *testing.T) {
	_, client := startAgent(t, gosnmp.Version1, interfacesMIB(2, false))
	got := walkInterfaces(t, client, builtInTables(t, true))
	assert.Len(t, got, 2)
	for port := 1; port <= 2; port++ {
		s := got[fmt.Sprintf("port%d", port)]
		if assert.NotNil(t, s.RxPackets) && assert.NotNil(t, s.TxPackets) && assert.NotNil(t, s.RxErrors) {
			assert.Equal(t, int64(reading(11, port)), *s.RxPackets)
			assert.Equal(t, int64(reading(17, port)), *s.TxPackets)
			assert.Equal(t, int64(reading(14, port)), *s.RxErrors)
		}
		// ifSpeed is bits per second.
		if assert.NotNil(t, s.SpeedMbps) {
			assert.Equal(t, int64(100), *s.SpeedMbps)
		}
	}
}
