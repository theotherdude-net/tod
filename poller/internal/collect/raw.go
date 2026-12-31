package collect

import (
	"encoding/json"
	"log/slog"
	"net/netip"
	"time"

	"github.com/google/uuid"
)

const maxRawMessage = 512 << 10

// rawBatch is what the API forwards for one agent binding and revision. The
// API attributed it from the enrollment. Nothing here is trusted until the
// subject and the current assignment agree with it.
type rawBatch struct {
	TenantID  uuid.UUID  `json:"tenant_id"`
	SiteID    uuid.UUID  `json:"site_id"`
	DeviceID  uuid.UUID  `json:"device_id"`
	BindingID uuid.UUID  `json:"binding_id"`
	AgentID   uuid.UUID  `json:"agent_id"`
	Revision  int64      `json:"revision"`
	Protocol  string     `json:"protocol"`
	Address   netip.Addr `json:"address"`
	Records   []struct {
		ID   uuid.UUID `json:"id"`
		At   time.Time `json:"at"`
		Data []byte    `json:"data"`
	} `json:"records"`
}

// Raw queues the records of one delivered batch and returns how many it took.
// Workers verify each against the assignment current at that moment, so a
// revocation also discards work that is already waiting.
func (in *Ingress) Raw(subject string, data []byte) int {
	var m rawBatch
	if len(data) > maxRawMessage || json.Unmarshal(data, &m) != nil ||
		(m.Protocol != "syslog" && m.Protocol != "trap" && m.Protocol != "flow") {
		slog.Warn("Invalid agent batch discarded")
		return 0
	}
	lost := Record{Source: m.Protocol}
	h := in.control.Health
	if subject != "telemetry.raw.main."+m.TenantID.String()+"."+m.BindingID.String() ||
		m.Revision < 1 || len(m.Records) == 0 || len(m.Records) > 256 {
		h.Drop(lost, "invalid", max(len(m.Records), 1))
		return 0
	}
	path := Path{Kind: "agent", Collector: "main", Listener: m.AgentID.String(), Protocol: m.Protocol, Verified: true,
		TenantID: m.TenantID, SiteID: m.SiteID, DeviceID: m.DeviceID}
	queued := 0
	for _, r := range m.Records {
		why := "invalid"
		if r.ID != uuid.Nil && !r.At.IsZero() && len(r.Data) > 0 {
			why = in.Queue.Offer(Packet{Data: r.Data, ID: r.ID, ReceivedAt: r.At.UTC(), Path: path,
				Address: m.Address.Unmap(), Binding: m.BindingID, Revision: m.Revision})
		}
		if why != "" {
			h.Drop(lost, why, 1)
			continue
		}
		queued++
	}
	return queued
}
