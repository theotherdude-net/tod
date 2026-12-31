package bus

import (
	"context"
	"encoding/json"
	"fmt"
	"time"

	"github.com/google/uuid"
)

// maxCheckPayload bounds one published result. The detail alone is held under 4 KB.
const maxCheckPayload = 8 << 10

// CheckResultEvent is one run of a service check from the server.
//
// Events are published to "device.checks.{TenantID}.{CheckID}". Latency and loss are null
// when the run did not measure them. State "error" or "unsupported" means the server could
// not run the check and says nothing about the target.
type CheckResultEvent struct {
	CheckID   string         `json:"check_id"`
	TenantID  string         `json:"tenant_id"`
	At        string         `json:"at"`    // RFC3339, the start of the run
	State     string         `json:"state"` // "ok", "fail", "error" or "unsupported"
	LatencyMS *float64       `json:"latency_ms"`
	LossPct   *float64       `json:"loss_pct"`
	Detail    map[string]any `json:"detail"`
}

// PublishCheck publishes one check result to NATS JetStream.
//
// Both identifiers must be UUIDs: they become subject tokens, and anything else could
// address another organization's subject or a wildcard.
func (p *Publisher) PublishCheck(ctx context.Context, event CheckResultEvent) error {
	tenant, err := uuid.Parse(event.TenantID)
	if err != nil {
		return fmt.Errorf("check result tenant: %w", err)
	}
	check, err := uuid.Parse(event.CheckID)
	if err != nil {
		return fmt.Errorf("check result id: %w", err)
	}
	switch event.State {
	case "ok", "fail", "error", "unsupported":
	default:
		return fmt.Errorf("check result state %q is not known", event.State)
	}
	if _, err = time.Parse(time.RFC3339, event.At); err != nil {
		return fmt.Errorf("check result time: %w", err)
	}
	event.TenantID, event.CheckID = tenant.String(), check.String()
	if event.Detail == nil {
		event.Detail = map[string]any{}
	}
	data, err := json.Marshal(event)
	if err != nil {
		return fmt.Errorf("marshalling check result: %w", err)
	}
	if len(data) > maxCheckPayload {
		return fmt.Errorf("check result is %d bytes, the limit is %d", len(data), maxCheckPayload)
	}
	subject := fmt.Sprintf("device.checks.%s.%s", event.TenantID, event.CheckID)
	if _, err = p.js.Publish(ctx, subject, data); err != nil {
		return fmt.Errorf("publishing to %s: %w", subject, err)
	}
	return nil
}
