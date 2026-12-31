package session

import (
	"context"
	"crypto/sha1"
	"encoding/base64"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"
)

func TestXpraReadinessRequiresClientPageAndBinaryUpgrade(t *testing.T) {
	var calls, upgrades atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/" {
			if r.Header.Get("Sec-WebSocket-Protocol") != "binary" {
				t.Error("missing binary protocol")
			}
			if upgrades.Add(1) == 1 {
				w.WriteHeader(http.StatusServiceUnavailable)
				return
			}
			digest := sha1.Sum([]byte(r.Header.Get("Sec-WebSocket-Key") + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"))
			w.Header().Set("Connection", "Upgrade")
			w.Header().Set("Upgrade", "websocket")
			w.Header().Set("Sec-WebSocket-Protocol", "binary")
			w.Header().Set("Sec-WebSocket-Accept", base64.StdEncoding.EncodeToString(digest[:]))
			w.WriteHeader(http.StatusSwitchingProtocols)
			return
		}
		if r.URL.Path != "/index.html" {
			t.Errorf("unexpected path %q", r.URL.Path)
		}
		switch calls.Add(1) {
		case 1:
			w.WriteHeader(http.StatusServiceUnavailable)
		case 2:
			_, _ = w.Write([]byte("loading"))
		default:
			_, _ = w.Write([]byte("<script src='js/Client.js'></script>"))
		}
	}))
	defer server.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	if err := WaitForXpraReady(ctx, "0.0.0.0", server.Listener.Addr().(*net.TCPAddr).Port); err != nil {
		t.Fatal(err)
	}
	if calls.Load() != 4 || upgrades.Load() != 2 {
		t.Fatalf("page attempts %d, upgrade attempts %d", calls.Load(), upgrades.Load())
	}
}

func TestXpraReadinessCancelsBlockedPage(t *testing.T) {
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		cancel()
		<-r.Context().Done()
	}))
	defer server.Close()
	err := WaitForXpraReady(ctx, "127.0.0.1", server.Listener.Addr().(*net.TCPAddr).Port)
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("expected cancellation, got %v", err)
	}
}
