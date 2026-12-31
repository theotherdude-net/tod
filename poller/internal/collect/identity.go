// Package collect handles bounded telemetry from assigned sources.
package collect

import (
	"errors"
	"net/netip"
	"time"

	"github.com/google/uuid"
)

// Path is supplied by the trusted ingress, never by packet contents. Verified
// means restricted local listener, authenticated agent or verified tunnel peer.
type Path struct {
	Now                                 time.Time
	Collector, Kind, Listener, Protocol string
	Verified, Hidden                    bool
	TenantID, SiteID, DeviceID          uuid.UUID
}

type Binding struct {
	ID       uuid.UUID  `json:"id"`
	TenantID uuid.UUID  `json:"tenant_id"`
	SiteID   uuid.UUID  `json:"site_id"`
	DeviceID uuid.UUID  `json:"device_id"`
	Revision int64      `json:"revision"`
	Path     string     `json:"path"`
	Listener string     `json:"listener"`
	Protocol string     `json:"protocol"`
	Address  netip.Addr `json:"address"`
	Enabled  bool       `json:"enabled"`
}

type Match struct {
	Binding        Binding
	Method, Reason string
}

type sender struct {
	path, listener, protocol string
	address                  netip.Addr
}

type Sources struct {
	collector       string
	issued, expires time.Time
	active          map[sender]Binding
	skipped         []uuid.UUID // assignments left out for their sender address
}

// NewSources freezes a single authenticated snapshot. An ambiguous key gets an
// empty binding regardless of order. Never substitute the first matching tenant.
// An assignment whose sender address no datagram can be attributed to is left
// out and counted, so that one such row does not stop collection for the rest.
func NewSources(collector string, issued, expires time.Time, rows []Binding) (*Sources, error) {
	if collector == "" || issued.IsZero() || !expires.After(issued) || expires.Sub(issued) > time.Minute {
		return nil, errors.New("invalid source snapshot")
	}
	s := &Sources{collector: collector, issued: issued, expires: expires, active: make(map[sender]Binding, len(rows))}
	ids := make(map[uuid.UUID]bool, len(rows))
	for _, b := range rows {
		if b.ID == uuid.Nil || ids[b.ID] || b.TenantID == uuid.Nil || b.DeviceID == uuid.Nil || b.Revision < 1 ||
			b.Listener == "" || !b.Address.IsValid() ||
			(b.Protocol != "syslog" && b.Protocol != "trap" && b.Protocol != "flow") ||
			(b.Path != "local" && b.Path != "agent" && b.Path != "vpn") || (b.Path == "agent" && b.SiteID == uuid.Nil) {
			return nil, errors.New("invalid source assignment")
		}
		ids[b.ID] = true
		if !b.Enabled {
			continue
		}
		// A zone is not part of where a datagram comes from. A row with one still
		// claims the sender it names, so that sender matches nothing: leaving the
		// row out must not hand the sender to another organization's row.
		key := sender{b.Path, b.Listener, b.Protocol, b.Address.WithZone("").Unmap()}
		zoned, global := b.Address.Zone() != "", key.address.IsGlobalUnicast()
		if zoned || !global {
			s.skipped = append(s.skipped, b.ID)
		}
		if !global {
			continue
		}
		if _, exists := s.active[key]; exists || zoned {
			b = Binding{}
		}
		s.active[key] = b
	}
	return s, nil
}

func Resolve(path Path, ip netip.Addr, s *Sources) Match {
	if path.Hidden {
		return Match{Reason: "hidden"}
	}
	if s == nil || path.Now.Before(s.issued) || !path.Now.Before(s.expires) {
		return Match{Reason: "stale"}
	}
	if !path.Verified {
		return Match{Reason: "unverified"}
	}
	if path.Collector != s.collector {
		return Match{Reason: "unknown"}
	}
	b, ok := s.active[sender{path.Kind, path.Listener, path.Protocol, ip.Unmap()}]
	if !ok {
		return Match{Reason: "unknown"}
	}
	if b.ID == uuid.Nil {
		return Match{Reason: "ambiguous"}
	}
	if path.Kind == "local" {
		return Match{Binding: b, Method: "bound"}
	}
	if path.TenantID != b.TenantID || path.SiteID != b.SiteID || path.DeviceID != b.DeviceID {
		return Match{Reason: "unverified"}
	}
	return Match{Binding: b, Method: path.Kind}
}
