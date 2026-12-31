package collect

import (
	"encoding/json"
	"log/slog"
	"sync/atomic"
	"time"

	"github.com/google/uuid"
)

// Control receives snapshots and health confirmations on one ordered subscription.
// Packet workers only load the published immutable Sources.
type Control struct {
	Sources atomic.Pointer[Sources]
	Limit   Limiter
	Health  *Health

	// Why the last snapshot was refused and how many assignments the last one
	// left out, so that each is logged when it changes and not twice a minute.
	refused string
	skipped int
}

func NewControl(now time.Time) *Control {
	return &Control{Health: &Health{
		boot: uuid.New(), started: now.UTC(), drops: make(map[dropKey]int64), unmatched: make(map[unknownKey]int64),
	}}
}

type limits struct {
	Rate   int `json:"device_rate"`
	Burst  int `json:"device_burst"`
	Tenant int `json:"tenant_rate"`
	Bytes  int `json:"tenant_bytes"`
}

func (c *Control) refuse(cause string) bool {
	if c.refused != cause {
		c.refused = cause
		slog.Warn("Assignment snapshot refused. Collection stops when the last accepted one expires", "cause", cause)
	}
	return false
}

// Apply takes a snapshot or a health confirmation. A repeated confirmation and
// a snapshot no newer than the current one are ordinary and are not logged.
func (c *Control) Apply(data []byte, now time.Time) bool {
	var msg struct {
		Boot            uuid.UUID `json:"boot_id"`
		Ack             int64
		Collector       string
		Issued, Expires time.Time
		Bindings        []Binding
		Limits          limits
	}
	if len(data) > 900<<10 || json.Unmarshal(data, &msg) != nil {
		return c.refuse("unreadable")
	}
	if msg.Ack > 0 {
		return c.Health.ack(msg.Boot, msg.Ack)
	}
	if msg.Issued.After(now) || !msg.Expires.After(now) {
		return c.refuse("not current by this clock")
	}
	if msg.Collector != "main" || msg.Bindings == nil || len(msg.Bindings) > 4096 || msg.Limits != (limits{200, 2000, 1000, tenantBytes}) {
		return c.refuse("unexpected collector, limits or size")
	}
	if prev := c.Sources.Load(); prev != nil && !msg.Issued.After(prev.issued) {
		return false
	}
	s, err := NewSources(msg.Collector, msg.Issued, msg.Expires, msg.Bindings)
	if err != nil {
		return c.refuse(err.Error())
	}
	c.Limit.Assign(s)
	c.Sources.Store(s)
	if c.refused != "" {
		c.refused = ""
		slog.Info("Assignment snapshot accepted again")
	}
	if n := len(s.skipped); n != c.skipped {
		c.skipped = n
		if n == 0 {
			slog.Info("No assignment is left out of collection any more")
		} else {
			// IDs only: the address is what is wrong with them and is not repeated here.
			slog.Warn("Assignments left out of collection for a sender address that cannot be used", "count", n, "assignments", s.skipped[:min(n, 8)])
		}
	}
	return true
}
