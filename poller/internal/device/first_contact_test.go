package device

import (
	"crypto/ecdsa"
	"crypto/rand"
	"crypto/x509"
	"strings"
	"testing"
	"time"
)

// A self-signed API certificate may have no subject alternative name. Even
// after adding the certificate to the trust roots, normal name checks fail.
// An independently confirmed fingerprint must still work in this case.
func TestConfirmedFirstLoginWithoutSubjectAlternativeName(t *testing.T) {
	pair := routerKeyPair(t, nil)
	original := CertFingerprint(pair.Leaf)
	leaf := *pair.Leaf
	leaf.IPAddresses, leaf.DNSNames = nil, nil
	key := pair.PrivateKey.(*ecdsa.PrivateKey)
	der, err := x509.CreateCertificate(rand.Reader, &leaf, &leaf, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	pair.Certificate = [][]byte{der}
	pair.Leaf, err = x509.ParseCertificate(der)
	if err != nil {
		t.Fatal(err)
	}
	roots := x509.NewCertPool()
	roots.AddCert(pair.Leaf)
	if _, err := pair.Leaf.Verify(x509.VerifyOptions{Roots: roots}); err != nil {
		t.Fatal(err)
	}
	if err := pair.Leaf.VerifyHostname("192.0.2.1"); err == nil {
		t.Fatal("expected a certificate without an IP subject alternative name")
	}

	router := startFakeRouter(t, pair)
	previous, err := FirstContactWithCertificate(original)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := connectAuto(router, nil, VerifyFirst, previous); err == nil || len(router.received()) != 0 {
		t.Fatal("login should stop before sending credentials for the old certificate")
	}
	matching, err := FirstContactWithCertificate(CertFingerprint(pair.Leaf))
	if err != nil {
		t.Fatal(err)
	}
	trust, err := connectAuto(router, nil, VerifyFirst, matching)
	if err != nil || trust.Fingerprint != SPKIFingerprint(pair.Leaf) || router.loginsWith(pinTestPass) != 1 {
		t.Fatalf("confirmed certificate was not usable: %v", err)
	}
	store := newMemPins()
	if _, err := store.RecordTLSPin(t.Context(), pinTestDev, trust.Fingerprint); err != nil {
		t.Fatal(err)
	}
	again, err := connectAuto(router, nil, "auto", DevicePins(store, pinTestDev))
	if err != nil || again.Method != TrustPin || router.loginsWith(pinTestPass) != 2 {
		t.Fatalf("subsequent login did not use the stored key: %v", err)
	}
}

func TestConfirmedFirstLoginRequiresTheExactCertificate(t *testing.T) {
	pair := routerKeyPair(t, nil)
	expected := CertFingerprint(pair.Leaf)
	pins, err := FirstContactWithCertificate(strings.ToUpper(expected))
	if err != nil {
		t.Fatal(err)
	}
	// The first comparison uses the whole certificate, even if a different
	// certificate was issued for the same key. Subsequent polls pin the key.
	reissued := startFakeRouter(t, routerCertForKey(t, pair.PrivateKey.(*ecdsa.PrivateKey), nil, 7))
	result := ProbeRouterOS("127.0.0.1", reissued.port, 0, pinTestUser, pinTestPass, 3*time.Second, nil, "verify_first", pins)
	if result.OK || result.Stage != StageTLS || result.Reason != "fingerprint_mismatch" || result.SuggestedTLSMode != "" {
		t.Fatalf("unexpected mismatch result: %+v", result)
	}
	if len(reissued.received()) != 0 {
		t.Fatal("a different certificate received a login")
	}

	router := startFakeRouter(t, pair)
	trust, err := connectAuto(router, nil, "verify_first", pins)
	if err != nil {
		t.Fatal(err)
	}
	if trust.CertFingerprint != expected || trust.Fingerprint != SPKIFingerprint(pair.Leaf) || router.loginsWith(pinTestPass) != 1 {
		t.Fatal("the first login did not return the verified public key")
	}
	store := newMemPins()
	if _, err = store.RecordTLSPin(t.Context(), pinTestDev, trust.Fingerprint); err != nil {
		t.Fatal(err)
	}
	if _, err = connectAuto(reissued, nil, "auto", DevicePins(store, pinTestDev)); err != nil {
		t.Fatal(err)
	}
}

func TestConfirmedFirstLoginCannotFallBack(t *testing.T) {
	for _, value := range []string{"", "abc", strings.Repeat("a", 62), strings.Repeat("x", 64)} {
		if _, err := FirstContactWithCertificate(value); err == nil {
			t.Fatal("accepted an incomplete certificate digest")
		}
	}
	router := startFakeRouter(t, routerKeyPair(t, nil))
	if _, err := connectAuto(router, nil, "verify_first", FirstContact()); err == nil {
		t.Fatal("accepted first contact without the expected certificate")
	}
	pins, err := FirstContactWithCertificate(CertFingerprint(router.cert))
	if err != nil {
		t.Fatal(err)
	}
	for _, mode := range []string{"plain", "insecure", "auto", "portal_ca", ""} {
		if _, err := connectAuto(router, nil, mode, pins); err == nil {
			t.Errorf("accepted verification request as %q", mode)
		}
	}
	if len(router.received()) != 0 {
		t.Fatal("inconsistent settings attempted login")
	}
}
