package device

import (
	"encoding/json"
	"net"
	"sync"
	"testing"
	"time"

	routeros "github.com/go-routeros/routeros/v3"
	"github.com/go-routeros/routeros/v3/proto"
)

func TestInterfaceInfoFields(t *testing.T) {
	// Verify struct compiles with expected fields and JSON tags.
	info := InterfaceInfo{
		Name:       "ether1",
		MacAddress: "aa:bb:cc:dd:ee:ff",
		Type:       "ether",
		Running:    true,
	}

	if info.Name != "ether1" {
		t.Errorf("Name = %q, want %q", info.Name, "ether1")
	}
	if info.MacAddress != "aa:bb:cc:dd:ee:ff" {
		t.Errorf("MacAddress = %q, want %q", info.MacAddress, "aa:bb:cc:dd:ee:ff")
	}
	if info.Type != "ether" {
		t.Errorf("Type = %q, want %q", info.Type, "ether")
	}
	if !info.Running {
		t.Error("Running = false, want true")
	}
}

func TestInterfaceMACLowercasing(t *testing.T) {
	tests := []struct {
		name  string
		input string
		want  string
	}{
		{name: "already lowercase", input: "aa:bb:cc:dd:ee:ff", want: "aa:bb:cc:dd:ee:ff"},
		{name: "uppercase", input: "AA:BB:CC:DD:EE:FF", want: "aa:bb:cc:dd:ee:ff"},
		{name: "mixed case", input: "Aa:Bb:Cc:Dd:Ee:Ff", want: "aa:bb:cc:dd:ee:ff"},
		{name: "empty", input: "", want: ""},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := normalizeMACAddress(tt.input)
			if got != tt.want {
				t.Errorf("normalizeMACAddress(%q) = %q, want %q", tt.input, got, tt.want)
			}
		})
	}
}

func TestInterfaceRunningParsing(t *testing.T) {
	tests := []struct {
		name  string
		input string
		want  bool
	}{
		{name: "true string", input: "true", want: true},
		{name: "false string", input: "false", want: false},
		{name: "empty string", input: "", want: false},
		{name: "yes string", input: "yes", want: false},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := parseRunning(tt.input)
			if got != tt.want {
				t.Errorf("parseRunning(%q) = %v, want %v", tt.input, got, tt.want)
			}
		})
	}
}

// RouterOS 7.25.3 prints .id as "*" and a hexadecimal number. On the lab router it equals the
// interface number in flows, SNMP and traps.
func TestInterfaceIndexIsTheHexadecimalID(t *testing.T) {
	for id, want := range map[string]int64{
		"*1": 1, "*9": 9, "*A": 10, "*F": 15, "*10": 16, "*19": 25, "*ff": 255,
		"": 0, "*": 0, "1A": 0, "*-1": 0, "*G": 0, "* 1": 0, "*1FFFFFFFFFFFFFFFF": 0,
	} {
		if got := interfaceIndex(id); got != want {
			t.Errorf("interfaceIndex(%q) = %d, want %d", id, got, want)
		}
	}
}

func linkHealth(v *int64) any {
	if v == nil {
		return nil
	}
	return *v
}

// The property names are the documented ones. They have not been read from a real v6 or v7 router.
func TestCollectInterfacesReadsLinkHealthAndLeavesMissingReadingsEmpty(t *testing.T) {
	client := newFakeRouterOS(t, map[string][][]string{
		"/interface/print": {
			{"!re", "=.id=*1", "=name=ether1", "=type=ether", "=running=true", "=rx-byte=10", "=tx-byte=20",
				"=rx-error=3", "=tx-error=0", "=rx-drop=4", "=tx-drop=5", "=link-downs=6", "=rx-packet=700", "=tx-packet=800"},
			{"!re", "=.id=*2", "=name=ether2", "=type=ether", "=running=false", "=rx-byte=1", "=tx-byte=2",
				"=rx-error=many", "=link-downs=-1", "=tx-drop="},
			{"!re", "=.id=*3", "=name=bridge1", "=type=bridge", "=rx-byte=1", "=tx-byte=2"},
		},
		"/interface/ethernet/print": {
			{"!re", "=name=ether1", "=rx-fcs-error=9"},
			{"!re", "=name=ether2"},
		},
	})
	got, err := CollectInterfaces(client)
	if err != nil || len(got) != 3 {
		t.Fatalf("%#v, %v", got, err)
	}
	e1 := got[0]
	for name, pair := range map[string][2]any{
		"rx_errors": {linkHealth(e1.RxErrors), int64(3)}, "tx_errors": {linkHealth(e1.TxErrors), int64(0)},
		"rx_drops": {linkHealth(e1.RxDrops), int64(4)}, "tx_drops": {linkHealth(e1.TxDrops), int64(5)},
		"link_downs": {linkHealth(e1.LinkDowns), int64(6)}, "fcs_errors": {linkHealth(e1.FcsErrors), int64(9)},
		"rx_packets": {linkHealth(e1.RxPackets), int64(700)}, "tx_packets": {linkHealth(e1.TxPackets), int64(800)},
	} {
		if pair[0] != pair[1] {
			t.Errorf("ether1 %s = %v, want %v", name, pair[0], pair[1])
		}
	}
	if e1.OperUp == nil || !*e1.OperUp || e1.RxBytes != 10 || e1.Index != 1 {
		t.Errorf("ether1 = %#v", e1)
	}
	// Unparsable, negative, empty and absent values are unknown, never zero.
	e2 := got[1]
	for name, v := range map[string]*int64{
		"rx_errors": e2.RxErrors, "tx_errors": e2.TxErrors, "rx_drops": e2.RxDrops, "tx_drops": e2.TxDrops,
		"link_downs": e2.LinkDowns, "fcs_errors": e2.FcsErrors, "rx_packets": e2.RxPackets,
	} {
		if v != nil {
			t.Errorf("ether2 %s = %d, want unknown", name, *v)
		}
	}
	if e2.OperUp == nil || *e2.OperUp {
		t.Errorf("ether2 is down: %#v", e2.OperUp)
	}
	if got[2].OperUp != nil || got[2].FcsErrors != nil {
		t.Errorf("bridge1 stated neither: %#v", got[2])
	}
}

// commandLog records the commands a fake router received.
func commandLog(t *testing.T, replies map[string][][]string) (*routeros.Client, func() []string) {
	t.Helper()
	clientConn, serverConn := net.Pipe()
	t.Cleanup(func() { serverConn.Close() })
	clientConn.SetDeadline(time.Now().Add(3 * time.Second))
	client, err := routeros.NewClient(clientConn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { client.Close() })
	var mu sync.Mutex
	var seen []string
	go func() {
		reader, writer := proto.NewReader(serverConn), proto.NewWriter(serverConn)
		for {
			command, err := reader.ReadSentence()
			if err != nil {
				return
			}
			mu.Lock()
			seen = append(seen, command.Word)
			mu.Unlock()
			for _, sentence := range append(replies[command.Word], []string{"!done"}) {
				writer.BeginSentence()
				for _, word := range sentence {
					writer.WriteWord(word)
				}
				if writer.EndSentence() != nil {
					return
				}
			}
		}
	}()
	return client, func() []string {
		mu.Lock()
		defer mu.Unlock()
		return append([]string(nil), seen...)
	}
}

// One extra command per poll, and none for a device with no ethernet port.
func TestCollectInterfacesAsksTheEthernetMenuOnceAndOnlyWithEthernetPorts(t *testing.T) {
	client, seen := commandLog(t, map[string][][]string{
		"/interface/print": {
			{"!re", "=name=ether1", "=type=ether", "=rx-byte=1", "=tx-byte=2"},
			{"!re", "=name=ether2", "=type=ether", "=rx-byte=1", "=tx-byte=2"},
		},
	})
	if _, err := CollectInterfaces(client); err != nil {
		t.Fatal(err)
	}
	if got := seen(); len(got) != 2 || got[0] != "/interface/print" || got[1] != "/interface/ethernet/print" {
		t.Errorf("commands = %v", got)
	}

	client, seen = commandLog(t, map[string][][]string{
		"/interface/print": {{"!re", "=name=lte1", "=type=lte", "=rx-byte=1", "=tx-byte=2", "=rx-error=1"}},
	})
	got, err := CollectInterfaces(client)
	if err != nil || len(got) != 1 || linkHealth(got[0].RxErrors) != int64(1) {
		t.Fatalf("%#v, %v", got, err)
	}
	if cmds := seen(); len(cmds) != 1 {
		t.Errorf("commands = %v, want only /interface/print", cmds)
	}
}

// A router that refuses the ethernet menu still returns its counters, and the connection stays usable.
func TestCollectInterfacesKeepsCountersWhenTheEthernetMenuFails(t *testing.T) {
	client := newFakeRouterOS(t, map[string][][]string{
		"/interface/print":          {{"!re", "=name=ether1", "=type=ether", "=rx-byte=10", "=tx-byte=20", "=rx-error=2"}},
		"/interface/ethernet/print": {{"!trap", "=message=no such command prefix"}},
		"/system/resource/print":    {{"!re", "=version=7.24.5"}},
	})
	got, err := CollectInterfaces(client)
	if err != nil || len(got) != 1 || got[0].RxBytes != 10 || linkHealth(got[0].RxErrors) != int64(2) || got[0].FcsErrors != nil {
		t.Fatalf("%#v, %v", got, err)
	}
	if info, err := ReadResources(client, false); err != nil || info.Version != "7.24.5" {
		t.Fatalf("connection unusable afterwards: %#v, %v", info, err)
	}
}

// An older API ignores the new keys and an interface with no readings adds none.
func TestInterfaceStatsJSONAddsOnlyOptionalKeys(t *testing.T) {
	plain, err := json.Marshal(InterfaceStats{Name: "ether1", RxBytes: 1, TxBytes: 2, Running: true, Type: "ether"})
	if err != nil || string(plain) != `{"name":"ether1","rx_bytes":1,"tx_bytes":2,"running":true,"type":"ether"}` {
		t.Fatalf("%s, %v", plain, err)
	}
	zero, up := int64(0), false
	full, err := json.Marshal(InterfaceStats{Name: "ether1", Type: "ether", RxErrors: &zero, OperUp: &up})
	if err != nil || string(full) != `{"name":"ether1","rx_bytes":0,"tx_bytes":0,"running":false,"type":"ether","oper_up":false,"rx_errors":0}` {
		t.Fatalf("a known zero must be sent: %s, %v", full, err)
	}
}
