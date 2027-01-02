package bus

import (
	"encoding/json"
	"testing"
	"time"
)

func TestProbeResponderRequiresExplicitFirstCertificateMode(t *testing.T) {
	nc, cleanup := startTestNATS(t)
	defer cleanup()
	responder := NewProbeResponder(nc)
	if err := responder.Start(); err != nil {
		t.Fatal(err)
	}
	defer responder.Stop()
	for _, request := range []map[string]any{
		{"tls_mode": "verify_first"},
		{"tls_mode": "verify_first", "expected_certificate_sha256": "short"},
		{"tls_mode": "auto", "expected_certificate_sha256": "short"},
	} {
		request["ip_address"] = "127.0.0.1"
		request["api_ssl_port"] = closedPort(t)
		body, err := json.Marshal(request)
		if err != nil {
			t.Fatal(err)
		}
		reply, err := nc.Request("device.probe.routeros", body, 2*time.Second)
		if err != nil {
			t.Fatal(err)
		}
		var response ProbeResponse
		if err = json.Unmarshal(reply.Data, &response); err != nil {
			t.Fatal(err)
		}
		if response.Error == "" || response.Stage != "" {
			t.Fatal("expected a rejected request before the TCP stage")
		}
	}
}
