package collect

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/gosnmp/gosnmp"
)

// Datagrams written by net-snmp 5.6.2.1 snmptrap and snmpinform on loopback,
// so the decoder is checked against a second implementation.
func trapFixtures(t testing.TB) map[string][]byte {
	t.Helper()
	raw, err := os.ReadFile("testdata/traps.json")
	if err != nil {
		t.Fatal(err)
	}
	var text map[string]string
	if err := json.Unmarshal(raw, &text); err != nil {
		t.Fatal(err)
	}
	out := map[string][]byte{}
	for name, value := range text {
		if out[name], err = hex.DecodeString(value); err != nil {
			t.Fatal(err)
		}
	}
	if len(out) != 13 {
		t.Fatalf("%d fixtures", len(out))
	}
	return out
}

func TestDecodeTrapKnown(t *testing.T) {
	fixtures := trapFixtures(t)
	known := []struct {
		name, oid, message string
		severity           int
	}{
		{"cold-start", "1.3.6.1.6.3.1.1.5.1", "cold start", 4},
		{"warm-start", "1.3.6.1.6.3.1.1.5.2", "warm start", 5},
		{"link-down", "1.3.6.1.6.3.1.1.5.3", "link down", 3},
		{"link-up", "1.3.6.1.6.3.1.1.5.4", "link up", 5},
		{"auth-failure", "1.3.6.1.6.3.1.1.5.5", "authentication failure", 4},
	}
	for _, version := range []string{"1", "2c"} {
		for _, k := range known {
			trap, err := DecodeTrap(fixtures["v"+version+"-"+k.name])
			if err != nil || trap.Version != version || trap.OID != k.oid || trap.Uptime == nil || *trap.Uptime != 12345 {
				t.Fatalf("v%s %s: %+v %v", version, k.name, trap, err)
			}
			var body struct {
				Severity *int
				Message  string
			}
			if json.Unmarshal(trap.Body(), &body) != nil || body.Message != k.message || body.Severity == nil || *body.Severity != k.severity {
				t.Fatalf("v%s %s: %s", version, k.name, trap.Body())
			}
		}
	}
}

func TestDecodeTrapBodies(t *testing.T) {
	fixtures := trapFixtures(t)
	raw, err := os.ReadFile("testdata/trap-events.json")
	if err != nil {
		t.Fatal(err)
	}
	var want map[string]any
	if err := json.Unmarshal(raw, &want); err != nil || len(want) != 3 {
		t.Fatal(err)
	}
	for name, expected := range want {
		trap, err := DecodeTrap(fixtures[name])
		if err != nil {
			t.Fatal(name, err)
		}
		var got any
		if json.Unmarshal(trap.Body(), &got) != nil || !reflect.DeepEqual(got, expected) {
			t.Errorf("%s\n got %s", name, trap.Body())
		}
	}
	// The unknown enterprise OID and the varbind order are kept as sent.
	trap, _ := DecodeTrap(fixtures["v2c-vendor"])
	for i, v := range trap.Varbinds {
		if v.OID != fmt.Sprintf("1.3.6.1.4.1.14988.1.1.99.%d", i+1) {
			t.Fatalf("order: %+v", trap.Varbinds)
		}
	}
}

func TestDecodeTrapNeverKeepsCommunity(t *testing.T) {
	secret := "fixture-community"
	for name, data := range trapFixtures(t) {
		if !bytes.Contains(data, []byte(secret)) {
			t.Fatalf("%s: fixture lacks the community", name)
		}
		trap, err := DecodeTrap(data)
		text := fmt.Sprintf("%+v %v %s", trap, err, trap.Body())
		if strings.Contains(text, secret) || strings.Contains(text, hex.EncodeToString([]byte(secret))) {
			t.Fatalf("%s: community kept: %s", name, text)
		}
	}
}

func TestDecodeTrapRefusals(t *testing.T) {
	fixtures := trapFixtures(t)
	if _, err := DecodeTrap(fixtures["v2c-inform"]); !errors.Is(err, ErrInform) {
		t.Fatalf("inform: %v", err)
	}
	v3 := &gosnmp.SnmpPacket{Version: gosnmp.Version3, PDUType: gosnmp.SNMPv2Trap, SecurityModel: gosnmp.UserSecurityModel,
		MsgFlags: gosnmp.NoAuthNoPriv, SecurityParameters: &gosnmp.UsmSecurityParameters{UserName: "fixture"}}
	data, err := v3.MarshalMsg()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := DecodeTrap(data); err == nil || errors.Is(err, ErrInform) {
		t.Fatalf("v3: %v", err)
	}
	// A response or request PDU is not a trap.
	get := &gosnmp.SnmpPacket{Version: gosnmp.Version2c, Community: "x", PDUType: gosnmp.GetRequest,
		Variables: []gosnmp.SnmpPDU{{Name: ".1.3.6.1.2.1.1.3.0", Type: gosnmp.Null}}}
	if data, err = get.MarshalMsg(); err != nil {
		t.Fatal(err)
	}
	if _, err := DecodeTrap(data); err == nil {
		t.Fatal("request accepted as a trap")
	}
	// A v2c trap without snmpTrapOID has no identity.
	bare := &gosnmp.SnmpPacket{Version: gosnmp.Version2c, Community: "x", PDUType: gosnmp.SNMPv2Trap,
		Variables: []gosnmp.SnmpPDU{{Name: ".1.3.6.1.2.1.1.3.0", Type: gosnmp.TimeTicks, Value: uint32(1)}}}
	if data, err = bare.MarshalMsg(); err != nil {
		t.Fatal(err)
	}
	if _, err := DecodeTrap(data); err == nil {
		t.Fatal("trap without an OID accepted")
	}
	// Every truncation of every capture is an error or a trap, never a panic.
	for name, data := range fixtures {
		for n := range len(data) {
			if trap, err := DecodeTrap(data[:n]); err == nil {
				t.Fatalf("%s cut at %d accepted: %+v", name, n, trap)
			}
		}
	}
}

func TestDecodeTrapBounds(t *testing.T) {
	packet := &gosnmp.SnmpPacket{Version: gosnmp.Version2c, Community: "x", PDUType: gosnmp.SNMPv2Trap, Variables: []gosnmp.SnmpPDU{
		{Name: ".1.3.6.1.2.1.1.3.0", Type: gosnmp.TimeTicks, Value: uint32(9)},
		{Name: ".1.3.6.1.6.3.1.1.4.1.0", Type: gosnmp.ObjectIdentifier, Value: ".1.3.6.1.4.1.14988.1.1.99.0.1"},
	}}
	for i := range 200 {
		packet.Variables = append(packet.Variables, gosnmp.SnmpPDU{Name: fmt.Sprintf(".1.3.6.1.4.1.14988.1.1.99.%d", i+1),
			Type: gosnmp.OctetString, Value: []byte(strings.Repeat(`"<é`, 30))})
	}
	data, err := packet.MarshalMsg()
	if err != nil {
		t.Fatal(err)
	}
	trap, err := DecodeTrap(data)
	if err != nil || !trap.Truncated || trap.Count != 200 || len(trap.Varbinds) == 0 || len(trap.Varbinds) >= 200 {
		t.Fatalf("%d of %d %v %v", len(trap.Varbinds), trap.Count, trap.Truncated, err)
	}
	for i, v := range trap.Varbinds {
		if v.OID != fmt.Sprintf("1.3.6.1.4.1.14988.1.1.99.%d", i+1) {
			t.Fatal("order lost")
		}
	}
	checkTrapBounds(t, trap)
	// Text that could drive a terminal is stored as hex.
	packet.Variables = append(packet.Variables[:2], gosnmp.SnmpPDU{Name: ".1.3.6.1.4.1.14988.1.1.99.1", Type: gosnmp.OctetString, Value: []byte("a\x1b[2Jb")})
	if data, err = packet.MarshalMsg(); err != nil {
		t.Fatal(err)
	}
	trap, err = DecodeTrap(data)
	if err != nil || len(trap.Varbinds) != 1 || trap.Varbinds[0] != (Varbind{"1.3.6.1.4.1.14988.1.1.99.1", "hex", "611b5b324a62"}) {
		t.Fatalf("%+v %v", trap, err)
	}
}

func checkTrapBounds(t *testing.T, trap Trap) {
	t.Helper()
	var body struct {
		Message    string
		Attributes json.RawMessage
	}
	if err := json.Unmarshal(trap.Body(), &body); err != nil || body.Message == "" {
		t.Fatalf("%s: %v", trap.Body(), err)
	}
	// Go escapes at least as much as jsonb text, which adds a space after each separator.
	if len(body.Attributes)+2*bytes.Count(body.Attributes, []byte(",")) > 8192 {
		t.Fatalf("attributes %d bytes", len(body.Attributes))
	}
	for _, v := range trap.Varbinds {
		for _, r := range v.OID + v.Type + v.Value {
			if r < 0x20 || r == 0x7f {
				t.Fatalf("control character in %+v", v)
			}
		}
	}
}

func TestDecodeEventTrap(t *testing.T) {
	fixtures := trapFixtures(t)
	body, drop := DecodeEvent("trap", fixtures["v2c-link-down"], time.Now())
	if drop != "" || !bytes.Contains(body, []byte(`"message":"link down"`)) {
		t.Fatalf("%s %q", body, drop)
	}
	if body, drop = DecodeEvent("trap", fixtures["v2c-inform"], time.Now()); drop != "unsupported_inform" || body != nil {
		t.Fatalf("%s %q", body, drop)
	}
	if body, drop = DecodeEvent("trap", []byte("not ber"), time.Now()); drop != "invalid" || body != nil {
		t.Fatalf("%s %q", body, drop)
	}
}

func FuzzDecodeTrap(f *testing.F) {
	for _, data := range trapFixtures(f) {
		f.Add(data)
	}
	f.Fuzz(func(t *testing.T, data []byte) {
		if trap, err := DecodeTrap(data); err == nil {
			checkTrapBounds(t, trap)
		}
	})
}

// Link traps a CHR 7.25.3 sent when a link was pulled and restored, captured on 2026-12-24.
// RouterOS sends the interface index and states but no interface name.
func TestDecodeTrapRouterCaptures(t *testing.T) {
	var rows []struct {
		Hex  string
		Want json.RawMessage
	}
	data, err := os.ReadFile("testdata/chr-7.25.3-traps.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &rows); err != nil || len(rows) != 10 {
		t.Fatal(err, len(rows))
	}
	for i, r := range rows {
		packet, _ := hex.DecodeString(r.Hex)
		trap, err := DecodeTrap(packet)
		if err != nil {
			t.Fatalf("row %d: %v", i, err)
		}
		var got, want any
		if json.Unmarshal(trap.Body(), &got) != nil || json.Unmarshal(r.Want, &want) != nil {
			t.Fatal("invalid JSON")
		}
		if !reflect.DeepEqual(got, want) {
			t.Errorf("row %d\n got %s\nwant %s", i, trap.Body(), r.Want)
		}
		if strings.Contains(string(trap.Body()), "fixture-community") {
			t.Errorf("row %d keeps the community", i)
		}
	}
}
