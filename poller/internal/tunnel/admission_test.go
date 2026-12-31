package tunnel

import (
	"encoding/base64"
	"io"
	"net"
	"strconv"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
)

func TestTunnelRequiresCapabilityBeforeRouterDial(t *testing.T) {
	router, err := net.Listen("tcp", "127.0.0.1:0")
	require.NoError(t, err)
	defer router.Close()
	connected := make(chan struct{}, 1)
	go func() {
		conn, acceptErr := router.Accept()
		if acceptErr == nil {
			connected <- struct{}{}
			conn.Close()
		}
	}()

	mgr := NewManager(49070, 49079, 5*time.Minute)
	defer mgr.Shutdown()
	opened, err := mgr.OpenTunnel("device", "tenant", "user", router.Addr().String())
	require.NoError(t, err)
	token, err := base64.RawURLEncoding.DecodeString(opened.AccessToken)
	require.NoError(t, err)
	require.Len(t, token, 32)

	client, err := net.Dial("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(opened.LocalPort)))
	require.NoError(t, err)
	defer client.Close()
	_, err = client.Write(make([]byte, 32))
	require.NoError(t, err)
	require.NoError(t, client.SetReadDeadline(time.Now().Add(time.Second)))
	_, err = client.Read(make([]byte, 1))
	require.ErrorIs(t, err, io.EOF)
	select {
	case <-connected:
		t.Fatal("router was contacted without the capability")
	case <-time.After(50 * time.Millisecond):
	}
}

func TestTunnelForwardsAfterCapability(t *testing.T) {
	routerAddr, cleanup := mockRouter(t)
	defer cleanup()
	mgr := NewManager(49080, 49089, 5*time.Minute)
	defer mgr.Shutdown()
	opened, err := mgr.OpenTunnel("device", "tenant", "user", routerAddr)
	require.NoError(t, err)
	token, err := base64.RawURLEncoding.DecodeString(opened.AccessToken)
	require.NoError(t, err)

	client, err := net.Dial("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(opened.LocalPort)))
	require.NoError(t, err)
	defer client.Close()
	_, err = client.Write(append(token, []byte("hello")...))
	require.NoError(t, err)
	got := make([]byte, 5)
	_, err = io.ReadFull(client, got)
	require.NoError(t, err)
	require.Equal(t, "hello", string(got))
}

func TestTunnelCloseInterruptsPendingAdmission(t *testing.T) {
	mgr := NewManager(49090, 49099, 5*time.Minute)
	defer mgr.Shutdown()
	opened, err := mgr.OpenTunnel("device", "tenant", "user", "127.0.0.1:8291")
	require.NoError(t, err)
	client, err := net.Dial("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(opened.LocalPort)))
	require.NoError(t, err)
	defer client.Close()
	done := make(chan error, 1)
	go func() { done <- mgr.CloseTunnel(opened.TunnelID) }()
	select {
	case err := <-done:
		require.NoError(t, err)
	case <-time.After(time.Second):
		t.Fatal("close waited for an unauthenticated client")
	}
}
