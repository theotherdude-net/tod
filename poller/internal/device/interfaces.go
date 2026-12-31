package device

import (
	"fmt"
	"log/slog"
	"strconv"
	"strings"

	routeros "github.com/go-routeros/routeros/v3"
)

// InterfaceStats holds the traffic counters for a single RouterOS interface.
type InterfaceStats struct {
	Name    string `json:"name"`
	RxBytes int64  `json:"rx_bytes"`
	TxBytes int64  `json:"tx_bytes"`
	Running bool   `json:"running"`
	Type    string `json:"type"`
	// Index is the number flows, SNMP and traps use for this interface. Zero when unknown.
	Index int64 `json:"index,omitempty"`

	// Link health readings. Nil means the device did not state the value, which is never zero.
	OperUp    *bool  `json:"oper_up,omitempty"`
	SpeedMbps *int64 `json:"speed_mbps,omitempty"`
	RxErrors  *int64 `json:"rx_errors,omitempty"`
	TxErrors  *int64 `json:"tx_errors,omitempty"`
	FcsErrors *int64 `json:"fcs_errors,omitempty"`
	RxDrops   *int64 `json:"rx_drops,omitempty"`
	TxDrops   *int64 `json:"tx_drops,omitempty"`
	LinkDowns *int64 `json:"link_downs,omitempty"`
	RxPackets *int64 `json:"rx_packets,omitempty"`
	TxPackets *int64 `json:"tx_packets,omitempty"`
}

// reading parses a counter. A missing, empty, negative or unreadable value is unknown.
func reading(m map[string]string, key string) *int64 {
	n, err := strconv.ParseInt(m[key], 10, 64)
	if err != nil || n < 0 {
		return nil
	}
	return &n
}

// interfaceIndex reads a RouterOS .id, "*" and a hexadecimal number. Anything else is zero.
func interfaceIndex(id string) int64 {
	hex, ok := strings.CutPrefix(id, "*")
	if !ok {
		return 0
	}
	n, err := strconv.ParseUint(hex, 16, 63)
	if err != nil {
		return 0
	}
	return int64(n)
}

// CollectInterfaces queries the RouterOS device for per-interface traffic
// counters and link health readings via /interface/print. A device with an
// ethernet port is asked one more command, /interface/ethernet/print, for frame
// check errors. That command failing leaves those readings unknown.
//
// Returns a slice of InterfaceStats. On error, returns an empty slice and the
// error — the caller decides whether to skip the device or log a warning.
func CollectInterfaces(client *routeros.Client) ([]InterfaceStats, error) {
	reply, err := client.Run(
		"/interface/print",
		"=.proplist=.id,name,rx-byte,tx-byte,running,type,"+
			"rx-error,tx-error,rx-drop,tx-drop,link-downs,rx-packet,tx-packet",
	)
	if err != nil {
		return nil, fmt.Errorf("running /interface/print: %w", err)
	}

	stats := make([]InterfaceStats, 0, len(reply.Re))
	ethernet := false
	for _, sentence := range reply.Re {
		m := sentence.Map
		ethernet = ethernet || m["type"] == "ether"
		var operUp *bool
		if state, ok := m["running"]; ok {
			up := state == "true"
			operUp = &up
		}

		rxBytes, err := strconv.ParseInt(m["rx-byte"], 10, 64)
		if err != nil {
			slog.Warn("could not parse rx-byte for interface", "interface", m["name"], "value", m["rx-byte"])
			rxBytes = 0
		}

		txBytes, err := strconv.ParseInt(m["tx-byte"], 10, 64)
		if err != nil {
			slog.Warn("could not parse tx-byte for interface", "interface", m["name"], "value", m["tx-byte"])
			txBytes = 0
		}

		stats = append(stats, InterfaceStats{
			Name:    m["name"],
			RxBytes: rxBytes,
			TxBytes: txBytes,
			Running: m["running"] == "true",
			Type:    m["type"],
			Index:   interfaceIndex(m[".id"]),

			OperUp:    operUp,
			RxErrors:  reading(m, "rx-error"),
			TxErrors:  reading(m, "tx-error"),
			RxDrops:   reading(m, "rx-drop"),
			TxDrops:   reading(m, "tx-drop"),
			LinkDowns: reading(m, "link-downs"),
			RxPackets: reading(m, "rx-packet"),
			TxPackets: reading(m, "tx-packet"),
		})
	}
	if !ethernet {
		return stats, nil
	}
	reply, err = client.Run("/interface/ethernet/print", "=.proplist=name,rx-fcs-error")
	if err != nil {
		slog.Debug("could not read ethernet frame check errors", "error", err)
		return stats, nil
	}
	fcs := make(map[string]*int64, len(reply.Re))
	for _, sentence := range reply.Re {
		fcs[sentence.Map["name"]] = reading(sentence.Map, "rx-fcs-error")
	}
	for i := range stats {
		stats[i].FcsErrors = fcs[stats[i].Name]
	}

	return stats, nil
}

// InterfaceInfo holds basic interface identity data from a RouterOS device.
// This is used for link discovery — MAC addresses identify which device owns
// each end of a network link.
type InterfaceInfo struct {
	Name       string `json:"name"`
	MacAddress string `json:"mac_address"`
	Type       string `json:"type"`
	Running    bool   `json:"running"`
}

// normalizeMACAddress lowercases a MAC address for consistent matching.
func normalizeMACAddress(mac string) string {
	return strings.ToLower(mac)
}

// parseRunning converts a RouterOS "true"/"false" string to a Go bool.
func parseRunning(s string) bool {
	return s == "true"
}

// CollectInterfaceInfo queries the RouterOS device for all interfaces and
// returns their name, MAC address, type, and running status.
//
// The /interface/print command is version-agnostic (works on both v6 and v7).
// Entries with an empty mac-address (loopback, bridge without MAC) are skipped.
//
// Returns nil, nil when the device has no interfaces (matching the
// CollectWireless pattern — empty result is not an error).
func CollectInterfaceInfo(client *routeros.Client) ([]InterfaceInfo, error) {
	reply, err := client.Run("/interface/print")
	if err != nil {
		slog.Debug("failed to collect interface info", "error", err)
		return nil, nil
	}

	if len(reply.Re) == 0 {
		return nil, nil
	}

	result := make([]InterfaceInfo, 0, len(reply.Re))
	for _, s := range reply.Re {
		m := s.Map
		mac := m["mac-address"]
		if mac == "" {
			continue
		}

		result = append(result, InterfaceInfo{
			Name:       m["name"],
			MacAddress: normalizeMACAddress(mac),
			Type:       m["type"],
			Running:    parseRunning(m["running"]),
		})
	}

	if len(result) == 0 {
		return nil, nil
	}

	return result, nil
}
