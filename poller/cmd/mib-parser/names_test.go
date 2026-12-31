package main

import (
	"bytes"
	"encoding/json"
	"os"
	"reflect"
	"slices"
	"testing"
)

const bundled = "../../../backend/mibs"

func TestNamesFromBundledMIBs(t *testing.T) {
	names, skipped, err := Names(bundled)
	if err != nil {
		t.Fatal(err)
	}
	// These five import modules the bundle lacks (INET-ADDRESS-MIB, RFC-1212,
	// RFC1155-SMI, SNMP-FRAMEWORK-MIB, SNMP-TARGET-MIB), so they contribute no
	// names. Any change to this list must be noticed.
	if !reflect.DeepEqual(skipped, []string{"DISMAN-EVENT-MIB.txt", "IP-MIB.txt", "RFC1213-MIB.txt", "TCP-MIB.txt", "UDP-MIB.txt"}) {
		t.Fatalf("skipped %v", skipped)
	}
	want := map[string]Name{
		"1.3.6.1.6.3.1.1.5.3":    {"1.3.6.1.6.3.1.1.5.3", "linkDown", "IF-MIB", "notification"},
		"1.3.6.1.2.1.17.0.2":     {"1.3.6.1.2.1.17.0.2", "topologyChange", "BRIDGE-MIB", "notification"},
		"1.3.6.1.2.1.2.2.1.8":    {"1.3.6.1.2.1.2.2.1.8", "ifOperStatus", "IF-MIB", "object"},
		"1.3.6.1.2.1.31.1.1.1.1": {"1.3.6.1.2.1.31.1.1.1.1", "ifName", "IF-MIB", "object"},
	}
	seen := map[string]bool{}
	for i, n := range names {
		if seen[n.OID] || n.Name == "" || n.Module == "" || (n.Kind != "notification" && n.Kind != "object") {
			t.Fatalf("bad or repeated row %+v", n)
		}
		seen[n.OID] = true
		if i > 0 && !compareOID(names[i-1].OID, n.OID) {
			t.Fatalf("not sorted at %s", n.OID)
		}
		if expected, ok := want[n.OID]; ok {
			if n != expected {
				t.Fatalf("%+v", n)
			}
			delete(want, n.OID)
		}
	}
	if len(want) != 0 || len(names) < 500 {
		t.Fatalf("missing %v of %d", want, len(names))
	}
	again, _, _ := Names(bundled)
	if !slices.Equal(names, again) {
		t.Fatal("not deterministic")
	}
}

// names.json is what the migration loads. Regenerate it with
// `go run ./cmd/mib-parser --names ../backend/mibs > ../backend/mibs/names.json`.
func TestBundledNamesFileIsCurrent(t *testing.T) {
	names, _, err := Names(bundled)
	if err != nil {
		t.Fatal(err)
	}
	var out bytes.Buffer
	if err := writeNames(&out, names); err != nil {
		t.Fatal(err)
	}
	file, err := os.ReadFile(bundled + "/names.json")
	if err != nil || !bytes.Equal(file, out.Bytes()) {
		t.Fatalf("backend/mibs/names.json is stale: %v", err)
	}
	var rows [][4]string
	if err := json.Unmarshal(file, &rows); err != nil || len(rows) != len(names) {
		t.Fatal(err)
	}
}
