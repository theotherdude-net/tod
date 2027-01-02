package device

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"testing"
)

func TestPinnedConfigRequiresALivePinCheck(t *testing.T) {
	store := newMemPins()
	pins := DevicePins(store, pinTestDev)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	var info TrustInfo
	config := pins.tlsConfig(ctx, "192.0.2.10:8729", &info)
	if config.MinVersion < tls.VersionTLS12 || config.VerifyConnection == nil {
		t.Fatal("pinned TLS must enforce peer verification during the handshake")
	}
	if err := config.VerifyConnection(tls.ConnectionState{}); err == nil {
		t.Fatal("no certificate was presented")
	}
	peer := tls.ConnectionState{PeerCertificates: []*x509.Certificate{routerKeyPair(t, nil).Leaf}}
	cancel()
	if err := config.VerifyConnection(peer); !errors.Is(err, ErrPinUnavailable) {
		t.Fatalf("expected canceled lookup to fail closed, got %v", err)
	}
	if store.lookups != 0 || store.records != 0 || info.Method == TrustFirstUse {
		t.Fatal("a canceled lookup cannot establish first use")
	}
}
