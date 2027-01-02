package device

import (
	"crypto/ecdsa"
	"strings"
	"testing"
	"time"
)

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
