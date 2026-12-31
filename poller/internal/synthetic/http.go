package synthetic

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	maxBody      = 64 << 10
	maxRedirects = 3
)

// problem is a sentence an operator reads, used as an error.
type problem string

func (p problem) Error() string { return string(p) }

const (
	errScheme = problem("Only http:// and https:// addresses can be checked.")
	errUser   = problem("An address with a user name or password cannot be checked.")
	errTarget = problem("This is not a usable address.")
)

// parseTarget accepts a plain http or https URL with a host and no credentials.
func parseTarget(raw string) (*url.URL, error) {
	u, err := url.Parse(raw)
	if err != nil {
		return nil, errTarget
	}
	return usable(u)
}

// redirectTarget resolves a Location header against the URL that sent it and holds the
// result to the same rule as the first URL.
func redirectTarget(base *url.URL, location string) (*url.URL, error) {
	ref, err := url.Parse(location)
	if err != nil {
		return nil, errTarget
	}
	return usable(base.ResolveReference(ref))
}

func usable(u *url.URL) (*url.URL, error) {
	switch {
	case u.Scheme != "http" && u.Scheme != "https":
		return nil, errScheme
	case u.User != nil:
		return nil, errUser
	case u.Hostname() == "" || u.Opaque != "" || strings.HasSuffix(u.Host, ":"):
		return nil, errTarget
	}
	if _, err := portFor(u); err != nil {
		return nil, errTarget
	}
	// The path is encoded when the request is written. The query is sent as it stands, so
	// it is encoded here. A fragment is never sent.
	u.RawQuery, u.Fragment, u.RawFragment = escapeQuery(u.RawQuery), "", ""
	return u, nil
}

// escapeQuery percent-encodes every byte that may not stand in a query as it is. An
// existing %XX is kept, and a % that starts none becomes %25.
func escapeQuery(raw string) string {
	const hex = "0123456789ABCDEF"
	isHex := func(c byte) bool {
		return c >= '0' && c <= '9' || c >= 'a' && c <= 'f' || c >= 'A' && c <= 'F'
	}
	var b strings.Builder
	for i := 0; i < len(raw); i++ {
		c := raw[i]
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9',
			strings.IndexByte("-._~!$&'()*+,;=:@/?", c) >= 0,
			c == '%' && i+2 < len(raw) && isHex(raw[i+1]) && isHex(raw[i+2]):
			b.WriteByte(c)
		default:
			b.WriteByte('%')
			b.WriteByte(hex[c>>4])
			b.WriteByte(hex[c&15])
		}
	}
	return b.String()
}

func portFor(u *url.URL) (uint16, error) {
	if u.Port() == "" {
		if u.Scheme == "https" {
			return 443, nil
		}
		return 80, nil
	}
	port, err := strconv.ParseUint(u.Port(), 10, 16)
	if err != nil || port == 0 {
		return 0, errTarget
	}
	return uint16(port), nil
}

// http sends one GET or HEAD and follows at most three redirects. Each hop is resolved
// once, passed through the guard and connected to by address. The name is used only for
// the Host header and the TLS server name. No proxy, cookie or credential is involved,
// at most 64 KB of the response is read, and none of it is kept.
func (p *probe) http() Result {
	opt := p.check.Options
	method := opt.Method
	if method == "" {
		method = http.MethodGet
	}
	if method != http.MethodGet && method != http.MethodHead {
		return failed(StateError, "An HTTP check uses GET or HEAD.")
	}
	u, err := parseTarget(p.check.Target)
	if err != nil {
		return failed(StateError, err.Error())
	}
	start := time.Now()
	detail := map[string]any{}
	for redirects := 0; ; redirects++ {
		if redirects > 0 {
			detail["redirects"] = redirects
		}
		resp, stop := p.request(method, u, detail)
		if stop != nil {
			return stop.with(detail)
		}
		location := resp.Header.Get("Location")
		switch resp.StatusCode {
		case http.StatusMovedPermanently, http.StatusFound, http.StatusSeeOther,
			http.StatusTemporaryRedirect, http.StatusPermanentRedirect:
		default:
			location = ""
		}
		if location == "" {
			return p.verdict(resp, start, detail)
		}
		_ = resp.Body.Close()
		if redirects == maxRedirects {
			return failed(StateFail, "The target sent more than 3 redirects.").with(detail)
		}
		if u, err = redirectTarget(u, location); err != nil {
			return failed(StateFail, "The redirect cannot be followed. "+err.Error()).with(detail)
		}
	}
}

// request makes one request to one checked address and records its timings in detail.
func (p *probe) request(method string, u *url.URL, detail map[string]any) (*http.Response, *Result) {
	port, _ := portFor(u)
	lookup := time.Now()
	addrs, stop := p.addresses(u.Hostname())
	if stop != nil {
		return nil, stop
	}
	detail["dns_ms"] = ms(time.Since(lookup))
	// The transport connects and shakes hands on goroutines of its own, which can still be
	// at work after RoundTrip has given up. They write here, under the lock, and what they
	// have written is copied into the detail once, when RoundTrip returns.
	var mu sync.Mutex
	timings := map[string]any{}
	note := func(key string, value any) {
		mu.Lock()
		defer mu.Unlock()
		timings[key] = value
	}
	var tlsStart time.Time
	sent := time.Now()
	trace := &httptrace.ClientTrace{
		TLSHandshakeStart: func() {
			mu.Lock()
			defer mu.Unlock()
			tlsStart = time.Now()
		},
		TLSHandshakeDone: func(tls.ConnectionState, error) {
			mu.Lock()
			defer mu.Unlock()
			timings["tls_ms"] = ms(time.Since(tlsStart))
		},
		GotFirstResponseByte: func() { note("first_byte_ms", ms(time.Since(sent))) },
	}
	transport := &http.Transport{
		Proxy: nil, // never the environment's
		// The transport passes the URL's host here. It is ignored: the socket goes to an
		// address the guard has passed, and nothing resolves the name a second time.
		// Its context is ignored too. The transport lets a dial outlive a cancelled request
		// in case another request wants the connection; a check's dial ends with the check.
		DialContext: func(context.Context, string, string) (net.Conn, error) {
			dialled := time.Now()
			conn, ip, err := p.connect(p.ctx, "tcp", addrs, port)
			if err == nil {
				note("connect_ms", ms(time.Since(dialled)))
				note("address", ip.String())
			}
			return conn, err
		},
		DisableKeepAlives:      true,
		MaxResponseHeaderBytes: 32 << 10,
		TLSClientConfig:        &tls.Config{MinVersion: tls.VersionTLS12},
	}
	req, err := http.NewRequestWithContext(httptrace.WithClientTrace(p.ctx, trace), method, u.String(), nil)
	if err != nil {
		r := failed(StateError, errTarget.Error())
		return nil, &r
	}
	req.Header.Set("User-Agent", "TOD-check")
	// RoundTrip sends exactly one request: no redirect is followed and no cookie is stored.
	resp, err := transport.RoundTrip(req)
	if err != nil {
		transport.CloseIdleConnections() // and a connection that arrives late is closed
	}
	mu.Lock()
	for key, value := range timings {
		detail[key] = value
	}
	mu.Unlock()
	if err != nil {
		r := requestFailure(err)
		return nil, &r
	}
	detail["status"] = resp.StatusCode
	return resp, nil
}

func requestFailure(err error) Result {
	var refused *Refused
	var timeout net.Error
	var unknown x509.UnknownAuthorityError
	var invalid x509.CertificateInvalidError
	var hostname x509.HostnameError
	var verify *tls.CertificateVerificationError
	var record tls.RecordHeaderError
	switch {
	case errors.As(err, &refused):
		return failed(StateError, refused.Reason)
	case errors.Is(err, context.DeadlineExceeded), errors.As(err, &timeout) && timeout.Timeout():
		return failed(StateFail, "The request timed out.")
	case errors.As(err, &verify), errors.As(err, &unknown), errors.As(err, &invalid), errors.As(err, &hostname):
		return failed(StateFail, "The certificate is not trusted or does not match the name.")
	case errors.As(err, &record):
		return failed(StateFail, "The target did not answer with TLS.")
	}
	var op *net.OpError
	if errors.As(err, &op) && op.Op == "dial" {
		return connectFailure(err)
	}
	return failed(StateFail, "The target did not send a valid response.")
}

// verdict reads at most 64 KB, decides the state and drops the body.
func (p *probe) verdict(resp *http.Response, start time.Time, detail map[string]any) Result {
	opt := p.check.Options
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxBody))
	_ = resp.Body.Close()
	detail["bytes"] = len(body)
	r := Result{State: StateOK, LatencyMS: msPtr(time.Since(start)), Detail: detail}
	if err != nil {
		reason := "The response ended early."
		if p.ctx.Err() != nil {
			reason = "The response timed out."
		}
		return failed(StateFail, reason).with(detail)
	}
	if opt.Match != "" {
		detail["match"] = bytes.Contains(body, []byte(opt.Match))
	}
	status := resp.StatusCode
	switch {
	case opt.Status != 0 && status != opt.Status:
		r.State, detail["reason"] = StateFail, fmt.Sprintf("The server answered %d, not %d.", status, opt.Status)
	case opt.Status == 0 && (status < 200 || status >= 400):
		r.State, detail["reason"] = StateFail, fmt.Sprintf("The server answered %d.", status)
	case detail["match"] == false:
		r.State, detail["reason"] = StateFail, "The response does not contain the expected text."
	}
	return r
}
