package synthetic

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"math"
	"net"
	"net/netip"
	"strings"
	"syscall"
	"time"
)

// The four states a result may have. "error" and "unsupported" say that this place could
// not run the check. They never say anything about the target.
const (
	StateOK          = "ok"
	StateFail        = "fail"
	StateError       = "error"
	StateUnsupported = "unsupported"
)

// Options are the per-kind settings the API stores with a check.
type Options struct {
	Server   string `json:"server"`    // dns: the server to ask, an IP address
	Record   string `json:"record"`    // dns: the record type
	Method   string `json:"method"`    // http: GET or HEAD
	Status   int    `json:"status"`    // http: the status to expect, 0 for any below 400
	Match    string `json:"match"`     // http: text the response must contain
	WarnDays int    `json:"warn_days"` // certificate: fail this many days before expiry
}

// Check is one enabled check that runs from the server.
type Check struct {
	ID, TenantID, Kind, Target string
	Port                       int
	Options                    Options
	Interval, Timeout          time.Duration
	// Tunnel is the organization's own WireGuard subnet, the zero Prefix when it has none.
	Tunnel netip.Prefix
}

// Result is what one run found. Detail stays inside what the API keeps and never holds a response
// body, a whole certificate or a secret.
type Result struct {
	State              string
	LatencyMS, LossPct *float64
	Detail             map[string]any
}

// Dialer is the network as a check sees it. It cannot be handed a name to connect to:
// a connection goes to an address that Run has already passed through the guard.
type Dialer interface {
	// Resolve asks the resolver once.
	Resolve(ctx context.Context, name string) ([]netip.Addr, error)
	// Dial opens a "tcp" or "udp" connection to exactly this address.
	Dial(ctx context.Context, network string, to netip.AddrPort) (net.Conn, error)
	// Ping opens an unprivileged echo socket for this address. An error means there is none.
	Ping(ctx context.Context, to netip.Addr) (net.PacketConn, error)
}

const (
	maxDetail    = 3400 // bytes as the API measures a detail; it keeps at most 3500
	maxAddresses = 3    // addresses of one name that a connection is tried on
)

type probe struct {
	ctx   context.Context
	guard *Guard
	check Check
	net   Dialer
}

// Run carries out one check and always returns a result. Every address is resolved once,
// passed through the guard, and connected to as that address. The run ends when the
// check's timeout does.
func Run(ctx context.Context, g *Guard, c Check, d Dialer) Result {
	if c.Timeout <= 0 || c.Timeout > 10*time.Second {
		c.Timeout = 10 * time.Second
	}
	// Nothing is resolved or sent while the guard cannot tell whose an address is.
	if reason := g.closed(); reason != "" {
		return failed(StateError, reason)
	}
	timed, cancel := context.WithTimeout(ctx, c.Timeout)
	defer cancel()
	p := &probe{ctx: timed, guard: g, check: c, net: d}
	var r Result
	switch c.Kind {
	case "tcp":
		r = p.tcp()
	case "http":
		r = p.http()
	case "dns":
		r = p.dns()
	case "certificate":
		r = p.certificate()
	case "ping":
		r = p.ping()
	case "traceroute":
		r = unsupported("Traceroute needs a raw socket, which the server does not open.")
	default:
		r = unsupported("The server cannot run this kind of check.")
	}
	if ctx.Err() != nil {
		return failed(StateError, "The check was stopped before it finished.")
	}
	return bounded(settle(r))
}

func failed(state, reason string) Result {
	return Result{State: state, Detail: map[string]any{"reason": reason}}
}

func unsupported(reason string) Result { return failed(StateUnsupported, reason) }

// with returns the result carrying what was already learned, such as the redirect count.
func (r Result) with(detail map[string]any) Result {
	for key, value := range detail {
		if _, set := r.Detail[key]; !set {
			r.Detail[key] = value
		}
	}
	return r
}

func ms(d time.Duration) float64 { return math.Round(d.Seconds()*1e6) / 1e3 }

func msPtr(d time.Duration) *float64 { v := ms(d); return &v }

// bounded keeps the detail inside what the API stores. The API measures it with a space
// after each separator and with every character outside ASCII written as \uXXXX, so the
// count here allows for both, and overcounts separators that sit inside text.
func bounded(r Result) Result {
	raw, err := json.Marshal(r.Detail)
	size := 0
	for _, char := range string(raw) {
		switch {
		case char == ',' || char == ':':
			size += 2
		case char < 0x80:
			size++
		case char < 0x10000:
			size += 6
		default:
			size += 12
		}
	}
	if err == nil && size <= maxDetail {
		return r
	}
	// Nothing a run builds is this large: text from the network is plain and bounded.
	// This is the backstop, in the API's own words for a detail it could not keep.
	r.Detail = map[string]any{"note": "The detail could not be stored."}
	return r
}

// printable makes text from the network safe to store and steady in size: at most limit
// bytes, and every byte outside printable ASCII, every quote and every backslash a "?".
func printable(s string, limit int) string {
	b := []byte(s[:min(len(s), limit)])
	for i, c := range b {
		if c < 0x20 || c > 0x7e || c == '"' || c == '\\' {
			b[i] = '?'
		}
	}
	return string(b)
}

// reasonName is all an operator is told about a name that cannot be connected to, whether it
// does not exist, has no address, or leads to an address the guard refuses.
const reasonName = "The name could not be checked: it has no address the server can reach."

// addresses resolves host once and passes every address through the guard. One refused
// address refuses the check: a name that points partly at reserved addresses is not one to
// connect to at all. A literal address is never sent to the resolver.
func (p *probe) addresses(host string) ([]netip.Addr, *Result) {
	stop := func(state, reason string) ([]netip.Addr, *Result) {
		r := failed(state, reason)
		return nil, &r
	}
	var addrs []netip.Addr
	named := false
	host = strings.TrimSuffix(host, ".")
	if ip, err := netip.ParseAddr(host); err == nil {
		addrs = []netip.Addr{ip}
	} else {
		name, err := hostName(host)
		if err != nil {
			return stop(StateError, err.Error())
		}
		// The final dot makes the name fully qualified, so the resolver does not try it
		// under this server's own search domains.
		addrs, err = p.net.Resolve(p.ctx, name+".")
		var dnsErr *net.DNSError
		switch {
		case errors.As(err, &dnsErr) && dnsErr.IsNotFound, err == nil && len(addrs) == 0:
			return stop(StateFail, reasonName)
		case err != nil:
			return stop(StateError, "The server's resolver could not be reached.")
		}
		named = true
	}
	for i, ip := range addrs {
		if err := p.guard.AllowedFor(ip, p.check.TenantID, p.check.Tunnel); err != nil {
			if named {
				// The operator learns only that the name leads nowhere. Saying more would
				// tell which names resolve inside the server's own networks.
				slog.Info("a check's name resolves to an address the server refuses",
					"check_id", p.check.ID, "tenant_id", p.check.TenantID, "reason", err.Error())
				return stop(StateFail, reasonName)
			}
			return stop(StateError, err.Error())
		}
		addrs[i] = ip.Unmap()
	}
	return addrs[:min(len(addrs), maxAddresses)], nil
}

// hostName reads host, which has no final dot, as a DNS name in lower case. It refuses what
// is not plainly a name: other characters, an empty or overlong label, a last label that is
// a number (some resolvers read such a name as an address), and the names of this host.
func hostName(host string) (string, error) {
	name := strings.ToLower(host)
	if name == "" || len(name) > 253 {
		return "", errTarget
	}
	labels := strings.Split(name, ".")
	for _, label := range labels {
		if label == "" || len(label) > 63 {
			return "", errTarget
		}
		for _, c := range []byte(label) {
			if (c < 'a' || c > 'z') && (c < '0' || c > '9') && c != '-' && c != '_' {
				return "", errTarget
			}
		}
	}
	last := labels[len(labels)-1]
	if strings.Trim(last, "0123456789") == "" || strings.HasPrefix(last, "0x") || strings.Trim(last, "-") == "" {
		return "", errTarget
	}
	switch {
	case last == "localhost", name == "localhost.localdomain", name == "ip6-localhost", name == "ip6-loopback":
		return "", problem("This address points at the server itself.")
	}
	return name, nil
}

// connect tries the checked addresses in order and returns the first connection.
func (p *probe) connect(ctx context.Context, network string, addrs []netip.Addr, port uint16) (net.Conn, netip.Addr, error) {
	var last error
	for _, ip := range addrs {
		conn, err := p.net.Dial(ctx, network, netip.AddrPortFrom(ip, port))
		if err == nil {
			return conn, ip, nil
		}
		// An answer from the target counts for more than this server's own trouble with
		// another of its addresses, such as no IPv6 route.
		if last == nil || connectFailure(last).State != StateFail {
			last = err
		}
		if ctx.Err() != nil {
			break
		}
	}
	return nil, netip.Addr{}, last
}

// connectFailure says whether a failed connection is the target's failure or this place's.
func connectFailure(err error) Result {
	var refused *Refused
	var timeout net.Error
	switch {
	case errors.As(err, &refused):
		return failed(StateError, refused.Reason)
	case errors.Is(err, context.DeadlineExceeded), errors.As(err, &timeout) && timeout.Timeout():
		return failed(StateFail, "The connection timed out.")
	case errors.Is(err, syscall.ECONNREFUSED):
		return failed(StateFail, "The connection was refused.")
	case errors.Is(err, syscall.ECONNRESET):
		return failed(StateFail, "The connection was reset.")
	case errors.Is(err, syscall.EHOSTUNREACH):
		return failed(StateFail, "The address is unreachable.")
	case errors.Is(err, syscall.ENETUNREACH):
		return failed(StateError, "The server has no route to this address.")
	case errors.Is(err, syscall.EACCES), errors.Is(err, syscall.EPERM):
		return failed(StateError, "The connection was not permitted by the server's own system.")
	case errors.Is(err, syscall.EMFILE), errors.Is(err, syscall.ENFILE), errors.Is(err, syscall.ENOBUFS),
		errors.Is(err, syscall.EADDRNOTAVAIL), errors.Is(err, syscall.EAFNOSUPPORT):
		return failed(StateError, "The server could not open a connection.")
	}
	return failed(StateFail, "The connection failed.")
}

func (p *probe) tcp() Result {
	if p.check.Port < 1 || p.check.Port > 65535 {
		return failed(StateError, "A TCP check needs a port.")
	}
	addrs, stop := p.addresses(p.check.Target)
	if stop != nil {
		return *stop
	}
	start := time.Now()
	conn, ip, err := p.connect(p.ctx, "tcp", addrs, uint16(p.check.Port))
	if err != nil {
		return connectFailure(err)
	}
	took := time.Since(start)
	_ = conn.Close()
	return Result{State: StateOK, LatencyMS: msPtr(took), Detail: map[string]any{"address": ip.String()}}
}

// unsteady are the details that change from one run to the next while the target stays as
// it is: timings, counters and the days a certificate has left.
var unsteady = []string{
	"dns_ms", "connect_ms", "tls_ms", "first_byte_ms", "bytes", "days_left",
	"sent", "received", "min_ms", "max_ms",
}

// settle drops the unsteady details from an "ok" result. The API stores the detail of an
// "ok" result only when it differs from the one before, so it must not differ for nothing.
// A result that is not "ok" keeps them: they help to explain it.
func settle(r Result) Result {
	if r.State == StateOK {
		for _, key := range unsteady {
			delete(r.Detail, key)
		}
	}
	return r
}
