package synthetic

import (
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"math"
	"strings"
	"time"
)

const maxCertNames = 10

// certificate connects, completes a TLS handshake and reports on the certificate the
// target presents. The handshake accepts any certificate so that a bad one can be read;
// certResult then verifies it. A chain that does not verify is a finding about the target.
func (p *probe) certificate() Result {
	port := p.check.Port
	if port == 0 {
		port = 443
	}
	if port < 1 || port > 65535 {
		return failed(StateError, "This is not a usable port.")
	}
	host := strings.ToLower(strings.TrimSuffix(p.check.Target, "."))
	addrs, stop := p.addresses(p.check.Target)
	if stop != nil {
		return *stop
	}
	conn, ip, err := p.connect(p.ctx, "tcp", addrs, uint16(port))
	if err != nil {
		return connectFailure(err)
	}
	defer func() { _ = conn.Close() }()
	config := &tls.Config{InsecureSkipVerify: true} //nolint:gosec // read first, verify in certResult
	if name, err := hostName(host); err == nil {
		config.ServerName = name
	}
	start := time.Now()
	client := tls.Client(conn, config)
	if err = client.HandshakeContext(p.ctx); err != nil {
		if p.ctx.Err() != nil {
			return failed(StateFail, "The TLS handshake timed out.")
		}
		return failed(StateFail, "The TLS handshake failed.")
	}
	took := time.Since(start)
	warn := p.check.Options.WarnDays
	if warn <= 0 {
		warn = 14
	}
	r := certResult(client.ConnectionState().PeerCertificates, host, warn, time.Now(), nil)
	r.LatencyMS = msPtr(took)
	r.Detail["address"] = ip.String()
	return r
}

// certResult judges a presented chain for host at the time now. roots nil means the
// system's trusted authorities.
func certResult(chain []*x509.Certificate, host string, warnDays int, now time.Time, roots *x509.CertPool) Result {
	if len(chain) == 0 {
		return failed(StateFail, "The target presented no certificate.")
	}
	leaf := chain[0]
	intermediates := x509.NewCertPool()
	for _, cert := range chain[1:] {
		intermediates.AddCert(cert)
	}
	_, err := leaf.Verify(x509.VerifyOptions{DNSName: host, Roots: roots, Intermediates: intermediates, CurrentTime: now})
	status, reason := "ok", ""
	var invalid x509.CertificateInvalidError
	var hostname x509.HostnameError
	var unknown x509.UnknownAuthorityError
	switch {
	case err == nil:
	case now.After(leaf.NotAfter):
		status, reason = "expired", "The certificate expired on "+leaf.NotAfter.UTC().Format(time.DateOnly)+"."
	case errors.As(err, &hostname):
		status, reason = "name mismatch", "The certificate was not issued for this name."
	case errors.As(err, &unknown):
		status, reason = "untrusted", "The certificate is not trusted: its issuer is not a known authority."
	case errors.As(err, &invalid):
		status, reason = "invalid", "The certificate is not valid for this use or this time."
	default:
		status, reason = "invalid", "The certificate chain is not valid."
	}
	names := append([]string(nil), leaf.DNSNames...)
	for _, ip := range leaf.IPAddresses {
		names = append(names, ip.String())
	}
	total := len(names)
	names = names[:min(total, maxCertNames)]
	for i, name := range names {
		names[i] = printable(name, 100)
	}
	days := int(math.Floor(leaf.NotAfter.Sub(now).Hours() / 24))
	issuer := leaf.Issuer.CommonName
	if issuer == "" {
		issuer = leaf.Issuer.String()
	}
	r := Result{State: StateOK, Detail: map[string]any{
		"chain": status, "names": names, "names_total": total,
		"subject": printable(leaf.Subject.CommonName, 200), "issuer": printable(issuer, 200),
		"not_after": leaf.NotAfter.UTC().Format(time.RFC3339), "days_left": days,
	}}
	if status == "ok" && days < warnDays {
		reason = fmt.Sprintf("The certificate expires in %d days.", days)
	}
	if reason != "" {
		r.State, r.Detail["reason"] = StateFail, reason
	}
	return r
}
