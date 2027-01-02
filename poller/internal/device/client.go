// Package device handles RouterOS device connections and queries.
package device

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"time"

	routeros "github.com/go-routeros/routeros/v3"
)

// buildTLSConfig returns nil when a verified connection cannot be configured.
// Only explicit insecure mode opts out of identity verification; auto mode
// falls back to the pinned certificate (see pin.go).
func buildTLSConfig(caCertPEM []byte) *tls.Config {
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(caCertPEM) {
		return nil
	}
	return &tls.Config{RootCAs: pool, MinVersion: tls.VersionTLS12}
}

// dialAndLogin bounds the whole exchange with timeout: connect, TLS handshake
// and API login. The library dial helpers bound only the connect, so a peer
// that accepts the connection and then stays silent would hold the caller,
// and the message subscription it runs on, until the peer hangs up.
func dialAndLogin(addr, username, password string, tlsConfig *tls.Config, timeout time.Duration) (*routeros.Client, error) {
	dialer := &net.Dialer{Timeout: timeout}
	var conn net.Conn
	var err error
	if tlsConfig != nil {
		conn, err = tls.DialWithDialer(dialer, "tcp", addr, tlsConfig)
	} else {
		conn, err = dialer.Dial("tcp", addr)
	}
	if err != nil {
		return nil, err
	}
	if err := conn.SetDeadline(time.Now().Add(timeout)); err != nil {
		_ = conn.Close()
		return nil, err
	}
	client, err := routeros.NewClient(conn)
	if err == nil {
		err = client.Login(username, password)
	}
	if err != nil {
		_ = conn.Close()
		return nil, err
	}
	// Later commands carry their own limit (ExecuteCommandTimeout, withTimeout).
	if err := conn.SetDeadline(time.Time{}); err != nil {
		_ = conn.Close()
		return nil, err
	}
	return client, nil
}

// ConnectDevice establishes a connection to a RouterOS device. It is the only
// place a RouterOS API login is sent from.
//
// Connection strategy is governed by tlsMode:
//
//   - "auto" (default): CA-verified TLS when caCertPEM is supplied and
//     verifies. Otherwise the certificate is pinned on first use: the first
//     login records the peer's public key through pins, and every later
//     connection must present the same key before credentials are sent. A
//     different key returns *CertChangedError and nothing is sent. There is
//     no unverified or plain-text fallback.
//   - "portal_ca": CA-verified TLS only (strict).
//   - "insecure": TLS without any check of the peer. Explicit opt-out: the
//     credentials go to whatever answers on the address. No pinning.
//   - "plain": Explicit opt-in for plain-text API connection.
//
// pins is required in "auto" mode and ignored in the others. Use DevicePins
// for an enrolled device and FirstContact for one that has no row yet.
//
// Callers must call CloseDevice when done.
func ConnectDevice(ip string, sslPort, plainPort int, username, password string, timeout time.Duration, caCertPEM []byte, tlsMode string, pins *Pins) (*routeros.Client, TrustInfo, error) {
	sslAddr := fmt.Sprintf("%s:%d", ip, sslPort)

	if pins != nil && pins.firstCertificate != "" && tlsMode != VerifyFirst {
		return nil, TrustInfo{}, fmt.Errorf("certificate confirmation requires %s", VerifyFirst)
	}
	switch tlsMode {
	case VerifyFirst:
		if pins == nil || pins.firstCertificate == "" {
			return nil, TrustInfo{}, fmt.Errorf("first contact requires a certificate fingerprint")
		}
		return connectPinned(sslAddr, username, password, timeout, pins)

	case "plain":
		// Explicit opt-in: plain-text connection only
		plainAddr := fmt.Sprintf("%s:%d", ip, plainPort)
		slog.Debug("connecting to RouterOS device (plain — explicit opt-in)", "address", plainAddr)
		client, err := dialAndLogin(plainAddr, username, password, nil, timeout)
		if err != nil {
			return nil, TrustInfo{}, fmt.Errorf("plain-text connection to %s failed: %w", plainAddr, err)
		}
		slog.Debug("connected to RouterOS device (plain — explicit opt-in)", "address", plainAddr)
		return client, TrustInfo{Method: TrustPlain}, nil

	case "portal_ca":
		// Strict CA-verified TLS only
		verifiedTLS := buildTLSConfig(caCertPEM)
		if verifiedTLS == nil {
			return nil, TrustInfo{}, fmt.Errorf("portal_ca mode requires a valid CA cert but none available for %s", sslAddr)
		}
		slog.Debug("connecting to RouterOS device (CA-verified TLS)", "address", sslAddr)
		client, err := dialAndLogin(sslAddr, username, password, verifiedTLS, timeout)
		if err != nil {
			return nil, TrustInfo{}, fmt.Errorf("CA-verified TLS connection to %s failed: %w", sslAddr, err)
		}
		slog.Debug("connected with CA-verified TLS", "address", sslAddr)
		return client, TrustInfo{Method: TrustCA}, nil

	case "auto", "":
		// Empty means the legacy automatic default.
		if pins == nil {
			return nil, TrustInfo{}, fmt.Errorf("auto mode needs a certificate pin store for %s: %w", sslAddr, ErrPinUnavailable)
		}

		// Tier 1: CA-verified TLS (if CA cert available). A certificate the
		// CA vouches for needs no pin.
		if len(caCertPEM) > 0 {
			verifiedTLS := buildTLSConfig(caCertPEM)
			if verifiedTLS == nil {
				slog.Warn("invalid CA certificate in auto mode, using the pinned certificate", "address", sslAddr)
			} else {
				slog.Debug("connecting to RouterOS device (CA-verified TLS)", "address", sslAddr)
				client, err := dialAndLogin(sslAddr, username, password, verifiedTLS, timeout)
				if err == nil {
					slog.Debug("connected with CA-verified TLS", "address", sslAddr)
					return client, TrustInfo{Method: TrustCA}, nil
				}
				slog.Debug("CA-verified TLS failed, using the pinned certificate", "address", sslAddr, "error", err)
			}
		}

		// Tier 2: pinned certificate, recorded on first use.
		return connectPinned(sslAddr, username, password, timeout, pins)

	case "insecure":
		insecureTLS := &tls.Config{InsecureSkipVerify: true} //nolint:gosec // #nosec G402 -- explicit operator opt-out
		insecureTLS.MinVersion = tls.VersionTLS12
		slog.Debug("connecting to RouterOS device (insecure TLS)", "address", sslAddr)
		client, err := dialAndLogin(sslAddr, username, password, insecureTLS, timeout)
		if err != nil {
			return nil, TrustInfo{}, fmt.Errorf("insecure TLS connection to %s failed: %w", sslAddr, err)
		}
		slog.Debug("connected with insecure TLS", "address", sslAddr)
		return client, TrustInfo{Method: TrustInsecure}, nil

	default:
		return nil, TrustInfo{}, fmt.Errorf("unsupported RouterOS TLS mode")
	}
}

// RouterOS auto mode authenticates self-signed peers by their public key.
// Make the pin check part of the TLS configuration from construction. A
// missing or canceled lookup is never a first-use decision.
func (p *Pins) tlsConfig(ctx context.Context, addr string, info *TrustInfo) *tls.Config {
	return &tls.Config{
		MinVersion:         tls.VersionTLS12,
		InsecureSkipVerify: true, // VerifyConnection replaces CA and DNS verification.
		VerifyConnection: func(cs tls.ConnectionState) error {
			if len(cs.PeerCertificates) == 0 || cs.PeerCertificates[0] == nil {
				return fmt.Errorf("%s presented no certificate", addr)
			}
			if p == nil || ctx.Err() != nil {
				return fmt.Errorf("%w for %s", ErrPinUnavailable, addr)
			}
			leaf := cs.PeerCertificates[0]
			info.Fingerprint = SPKIFingerprint(leaf)
			info.CertFingerprint = CertFingerprint(leaf)
			if p.firstCertificate != "" && info.CertFingerprint != p.firstCertificate {
				return errFirstCertificate
			}
			pinned, err := p.lookup(ctx)
			if err == nil {
				err = ctx.Err()
			}
			if err != nil {
				return fmt.Errorf("%w for %s: %v", ErrPinUnavailable, addr, err)
			}
			switch pinned {
			case "":
				info.Method = TrustFirstUse
			case info.Fingerprint:
				info.Method = TrustPin
			default:
				return &CertChangedError{
					Address:      addr,
					Pinned:       pinned,
					Observed:     info.Fingerprint,
					ObservedCert: info.CertFingerprint,
				}
			}
			return nil
		},
	}
}

// connectPinned only records a first-use key after a successful login.
func connectPinned(sslAddr, username, password string, timeout time.Duration, pins *Pins) (*routeros.Client, TrustInfo, error) {
	// Bounds the pin lookup and the pin write, not the device exchange.
	ctx, cancel := context.WithTimeout(context.Background(), 2*timeout)
	defer cancel()

	info := TrustInfo{Method: TrustPin}
	pinnedTLS := pins.tlsConfig(ctx, sslAddr, &info)
	slog.Debug("connecting to RouterOS device (pinned TLS)", "address", sslAddr)
	client, err := dialAndLogin(sslAddr, username, password, pinnedTLS, timeout)
	if err != nil {
		var changed *CertChangedError
		if errors.As(err, &changed) {
			return nil, info, changed
		}
		if errors.Is(err, ErrPinUnavailable) || errors.Is(err, errFirstCertificate) {
			return nil, info, err
		}
		return nil, info, fmt.Errorf("TLS connection to %s failed (auto mode — no plain-text fallback): %w", sslAddr, err)
	}

	if info.Method == TrustFirstUse {
		stored, err := pins.record(ctx, info.Fingerprint)
		if err != nil {
			CloseDevice(client)
			return nil, info, fmt.Errorf("%w for %s: recording first use: %v", ErrPinUnavailable, sslAddr, err)
		}
		if stored != info.Fingerprint {
			// Another connection pinned a different key between the lookup
			// and this write. The stored pin wins.
			CloseDevice(client)
			return nil, info, &CertChangedError{
				Address:      sslAddr,
				Pinned:       stored,
				Observed:     info.Fingerprint,
				ObservedCert: info.CertFingerprint,
			}
		}
		slog.Info("pinned RouterOS API certificate on first use",
			"address", sslAddr, "device_id", pins.deviceID, "spki_sha256", info.Fingerprint)
	}
	slog.Debug("connected with pinned TLS", "address", sslAddr, "trust", info.Method)
	return client, info, nil
}

// CloseDevice closes a RouterOS client connection. Safe to call on a nil client.
func CloseDevice(c *routeros.Client) {
	if c == nil {
		return
	}
	c.Close()
}
