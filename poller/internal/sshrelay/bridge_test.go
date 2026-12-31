package sshrelay

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"nhooyr.io/websocket"
)

type endedShell struct{ err error }

func (s endedShell) Wait() error               { return s.err }
func (endedShell) WindowChange(int, int) error { return nil }

func TestBridgeShellExit(t *testing.T) {
	for _, tc := range []struct {
		name string
		err  error
		code websocket.StatusCode
	}{
		{"logout", nil, websocket.StatusNormalClosure},
		{"interruption", errors.New("lost"), websocket.StatusInternalError},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				ws, err := websocket.Accept(w, r, nil)
				if err != nil {
					t.Error(err)
					return
				}
				defer ws.CloseNow()
				var active int64
				child, stop := context.WithCancel(ctx)
				defer stop()
				bridge(child, stop, ws, endedShell{tc.err}, nil, strings.NewReader("last output"), strings.NewReader(""), &active)
			}))
			defer server.Close()
			conn, _, err := websocket.Dial(ctx, "ws"+strings.TrimPrefix(server.URL, "http"), nil)
			require.NoError(t, err)
			defer conn.CloseNow()
			_, data, err := conn.Read(ctx)
			require.NoError(t, err)
			require.Equal(t, "last output", string(data))
			_, _, err = conn.Read(ctx)
			require.Equal(t, tc.code, websocket.CloseStatus(err))
		})
	}
}
