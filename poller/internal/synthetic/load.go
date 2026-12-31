package synthetic

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/netip"
	"os"
	"time"

	"github.com/bsm/redislock"
	"github.com/jackc/pgx/v5/pgxpool"
)

// maxChecks bounds one load. An organization may hold 200 checks.
const maxChecks = 20000

// PgSource reads the enabled checks that run from the server, across all organizations,
// with each organization's own tunnel subnet. It reads only the columns a run needs.
type PgSource struct{ Pool *pgxpool.Pool }

// Checks returns the current list. A row that cannot be read is left out and logged.
func (s PgSource) Checks(ctx context.Context) ([]Check, error) {
	const query = `
		SELECT c.id::text, c.tenant_id::text, c.kind, c.target, c.port, c.options,
		       c.interval_s, c.timeout_s, v.subnet
		FROM checks c
		LEFT JOIN vpn_config v ON v.tenant_id = c.tenant_id AND v.is_enabled
		WHERE c.enabled AND c.from_server
		ORDER BY c.id
		LIMIT $1`
	rows, err := s.Pool.Query(ctx, query, maxChecks)
	if err != nil {
		return nil, fmt.Errorf("querying checks: %w", err)
	}
	defer rows.Close()
	var checks []Check
	for rows.Next() {
		var id, tenant, kind, target string
		var port *int32
		var options []byte
		var interval, timeout int32
		var subnet *string
		if err := rows.Scan(&id, &tenant, &kind, &target, &port, &options, &interval, &timeout, &subnet); err != nil {
			return nil, fmt.Errorf("scanning check: %w", err)
		}
		check, err := checkFromRow(id, tenant, kind, target, port, options, interval, timeout, subnet)
		if err != nil {
			slog.Warn("leaving out a check that cannot be read", "check_id", id, "error", err)
			continue
		}
		checks = append(checks, check)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("reading checks: %w", err)
	}
	if len(checks) == maxChecks {
		slog.Warn("more service checks than one poller loads; the rest do not run", "limit", maxChecks)
	}
	return checks, nil
}

// checkFromRow turns one stored check into one the runner accepts, inside the API's limits.
func checkFromRow(id, tenant, kind, target string, port *int32, options []byte, intervalS, timeoutS int32, subnet *string) (Check, error) {
	c := Check{ID: id, TenantID: tenant, Kind: kind, Target: target,
		Interval: time.Duration(min(max(intervalS, 30), 3600)) * time.Second,
		Timeout:  time.Duration(min(max(timeoutS, 1), 10)) * time.Second,
	}
	if port != nil {
		if *port < 1 || *port > 65535 {
			return Check{}, fmt.Errorf("port %d", *port)
		}
		c.Port = int(*port)
	}
	if len(options) > 0 {
		if err := json.Unmarshal(options, &c.Options); err != nil {
			return Check{}, fmt.Errorf("options: %w", err)
		}
	}
	if subnet != nil {
		// Unreadable means no tunnel, and the guard then refuses the whole tunnel space.
		if prefix, err := netip.ParsePrefix(*subnet); err == nil {
			c.Tunnel = prefix.Masked()
		}
	}
	return c, nil
}

// Start runs server-side checks until ctx ends. The guard is built from the operator's deny
// list, the one the API reads, and from the networks this poller is attached to. When
// either cannot be read, every check reports that the server is not configured to run it.
func Start(ctx context.Context, pool *pgxpool.Pool, locker *redislock.Client, sink Sink) {
	attached, err := AttachedNetworks()
	if err != nil {
		slog.Error("this poller's own networks cannot be read", "error", err)
	}
	guard := NewGuard(os.Getenv("TOD_DEVICE_DENY_CIDRS"), attached).WithSiteRoutes(os.Getenv("TOD_VPN_SITE_ROUTES"))
	if fault := guard.Fault(); fault != "" {
		slog.Error("service checks from the server are held back until this is put right",
			"variables", "TOD_DEVICE_DENY_CIDRS, TOD_VPN_SITE_ROUTES", "reason", fault)
	}
	NewScheduler(PgSource{Pool: pool}, sink, RedisLock{Client: locker}, guard).Run(ctx)
}
