package sshrelay

import (
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"sync/atomic"
	"time"

	"nhooyr.io/websocket"
)

type ControlMsg struct {
	Type string `json:"type"`
	Cols int    `json:"cols"`
	Rows int    `json:"rows"`
}

type shell interface {
	WindowChange(int, int) error
	Wait() error
}

func bridge(ctx context.Context, cancel context.CancelFunc, ws *websocket.Conn,
	sshSess shell, stdin io.WriteCloser, stdout, stderr io.Reader, lastActive *int64) {

	// WebSocket → SSH stdin
	go func() {
		defer cancel()
		for {
			typ, data, err := ws.Read(ctx)
			if err != nil {
				return
			}
			atomic.StoreInt64(lastActive, time.Now().UnixNano())

			if typ == websocket.MessageText {
				var ctrl ControlMsg
				if json.Unmarshal(data, &ctrl) != nil {
					continue
				}
				if ctrl.Type == "resize" && ctrl.Cols > 0 && ctrl.Cols <= 500 && ctrl.Rows > 0 && ctrl.Rows <= 200 {
					sshSess.WindowChange(ctrl.Rows, ctrl.Cols)
				}
				continue
			}
			if _, err := stdin.Write(data); err != nil {
				slog.Debug("SSH stdin write failed", "error", err)
				return
			}
		}
	}()

	// Drain both SSH streams before the WebSocket close frame. Cancelling
	// ws.Read first tears down the transport and turns logout into a 1006.
	defer cancel()
	done := make(chan error, 2)
	forward := func(src io.Reader, activity bool) {
		buf := make([]byte, 4096)
		for {
			n, err := src.Read(buf)
			if n > 0 {
				if activity {
					atomic.StoreInt64(lastActive, time.Now().UnixNano())
				}
				if writeErr := ws.Write(ctx, websocket.MessageBinary, buf[:n]); writeErr != nil {
					done <- writeErr
					return
				}
			}
			if err != nil {
				done <- err
				return
			}
		}
	}
	go forward(stdout, true)
	go forward(stderr, false)
	for range 2 {
		select {
		case <-ctx.Done():
			return
		case err := <-done:
			if err != io.EOF {
				ws.Close(websocket.StatusInternalError, "ssh stream failed")
				return
			}
		}
	}
	go func() { done <- sshSess.Wait() }()
	select {
	case <-ctx.Done():
	case err := <-done:
		if err == nil {
			ws.Close(websocket.StatusNormalClosure, "session ended")
		} else {
			slog.Debug("SSH shell ended without a successful exit", "error", err)
			ws.Close(websocket.StatusInternalError, "ssh shell interrupted")
		}
	case <-time.After(3 * time.Second):
		ws.Close(websocket.StatusInternalError, "ssh exit timed out")
	}
}
