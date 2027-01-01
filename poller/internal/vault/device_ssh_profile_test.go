package vault

import (
	"crypto/rand"
	"testing"

	"github.com/stretchr/testify/require"
	"github.com/theotherdude-net/tod/poller/internal/store"
)

func TestDeviceSSHProfileIsSeparateFromPolling(t *testing.T) {
	key := make([]byte, 32)
	_, err := rand.Read(key)
	require.NoError(t, err)
	cache := newTestCache(key)
	id := "ssh-profile"
	dev := store.Device{
		ID: "router", TenantID: "east", SSHCredentialProfileID: &id,
		ProfileEncryptedCredentials:    encryptLegacy(t, key, []byte(`{"type":"routeros","username":"api","password":"fixture"}`)),
		SSHProfileEncryptedCredentials: encryptLegacy(t, key, []byte(`{"type":"ssh_key","username":"backup","private_key":"example"}`)),
	}
	for _, inline := range []bool{false, true} {
		if inline {
			dev.EncryptedCredentials = encryptLegacy(t, key, []byte(`{"username":"local","password":"fixture"}`))
		}
		login, err := cache.GetDeviceSSHCredentials(dev)
		require.NoError(t, err)
		require.Equal(t, "backup", login.Username)
		require.NotEmpty(t, login.PrivateKey)
		require.Empty(t, login.Password)
		poll, _, err := cache.GetCredentials(dev.ID, dev.TenantID, nil, dev.EncryptedCredentials, nil, dev.ProfileEncryptedCredentials)
		require.NoError(t, err)
		if inline {
			require.Equal(t, "local", poll)
		} else {
			require.Equal(t, "api", poll)
		}
	}
	// Certificate upload uses SSH. Importing it requires the separate API login.
	upload, api, err := cache.GetCertDeployCredentials(dev)
	require.NoError(t, err)
	require.Equal(t, "backup", upload.Username)
	require.Empty(t, upload.Password)
	require.Equal(t, "local", api.Username)
	require.Equal(t, "fixture", api.Password)
	dev.SSHProfileEncryptedCredentials = encryptLegacy(t, key, []byte(`{"type":"ssh_key","username":"new","private_key":"replacement","password":"optional"}`))
	login, err := cache.GetDeviceSSHCredentials(dev)
	require.NoError(t, err)
	require.Equal(t, "new", login.Username)
	require.Equal(t, "optional", login.Password)
	// A missing, damaged or password-only key profile must not try the poller's password.
	for _, invalid := range [][]byte{nil, []byte("invalid"), dev.ProfileEncryptedCredentials} {
		dev.SSHProfileEncryptedCredentials = invalid
		login, err = cache.GetDeviceSSHCredentials(dev)
		require.Error(t, err)
		require.Nil(t, login)
	}
	dev.SSHCredentialProfileID = nil
	login, err = cache.GetDeviceSSHCredentials(dev)
	require.NoError(t, err)
	require.Equal(t, "local", login.Username)
	require.Empty(t, login.PrivateKey)
}
