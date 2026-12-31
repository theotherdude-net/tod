package device

import (
	"errors"
	"fmt"
	"testing"

	"github.com/stretchr/testify/assert"
)

func TestLoginRefused(t *testing.T) {
	for text, want := range map[string]bool{
		"from RouterOS device: invalid user name or password (6)":         true,
		"from RouterOS device: cannot log in":                             true,
		"dial tcp 192.0.2.1:8728: connect: connection refused":            false,
		"dial tcp 192.0.2.1:8728: i/o timeout":                            false,
		"TLS connection failed: remote error: tls: handshake failure":     false,
		"TLS connection to 192.0.2.1:8729 failed: read: connection reset": false,
	} {
		assert.Equal(t, want, LoginRefused(fmt.Errorf("connecting: %w", errors.New(text))), text)
	}
	assert.False(t, LoginRefused(&CertChangedError{}))
}
