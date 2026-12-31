package session

import (
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"net"
	"strconv"
	"sync"
	"time"
)

// tunnelRelay is private to one browser WinBox session. WinBox connects to its
// loopback port; the relay presents the tunnel capability before any WinBox data.
type tunnelRelay struct {
	listener   net.Listener
	upstream   string
	capability [32]byte
	mu         sync.Mutex
	conns      map[net.Conn]struct{}
	closed     bool
	wg         sync.WaitGroup
}

func ValidTunnelCapability(encoded string) bool {
	if len(encoded) != 43 {
		return false
	}
	decoded, err := base64.RawURLEncoding.DecodeString(encoded)
	return err == nil && len(decoded) == 32 && base64.RawURLEncoding.EncodeToString(decoded) == encoded
}

func newTunnelRelay(host string, port int, encoded string) (*tunnelRelay, error) {
	if !ValidTunnelCapability(encoded) {
		return nil, errors.New("invalid tunnel capability")
	}
	if host == "" || port < 1 || port > 65535 {
		return nil, errors.New("invalid tunnel destination")
	}
	decoded, _ := base64.RawURLEncoding.DecodeString(encoded)
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return nil, fmt.Errorf("listen for WinBox relay: %w", err)
	}
	r := &tunnelRelay{listener: listener, upstream: net.JoinHostPort(host, strconv.Itoa(port)), conns: make(map[net.Conn]struct{})}
	copy(r.capability[:], decoded)
	r.wg.Add(1)
	go r.accept()
	return r, nil
}

func (r *tunnelRelay) Addr() net.Addr { return r.listener.Addr() }

func (r *tunnelRelay) accept() {
	defer r.wg.Done()
	for {
		conn, err := r.listener.Accept()
		if err != nil {
			return
		}
		r.mu.Lock()
		if r.closed || len(r.conns) >= 8 {
			r.mu.Unlock()
			_ = conn.Close()
			continue
		}
		r.conns[conn] = struct{}{}
		r.wg.Add(1)
		r.mu.Unlock()
		go r.forward(conn)
	}
}

func (r *tunnelRelay) forward(client net.Conn) {
	defer r.wg.Done()
	defer func() {
		_ = client.Close()
		r.mu.Lock()
		delete(r.conns, client)
		r.mu.Unlock()
	}()
	upstream, err := net.DialTimeout("tcp", r.upstream, 10*time.Second)
	if err != nil {
		return
	}
	defer func() { _ = upstream.Close() }()
	if err := upstream.SetWriteDeadline(time.Now().Add(3 * time.Second)); err != nil {
		return
	}
	if _, err := upstream.Write(r.capability[:]); err != nil {
		return
	}
	if err := upstream.SetWriteDeadline(time.Time{}); err != nil {
		return
	}
	done := make(chan struct{}, 2)
	go func() { _, _ = io.Copy(upstream, client); done <- struct{}{} }()
	go func() { _, _ = io.Copy(client, upstream); done <- struct{}{} }()
	<-done
	_ = client.Close()
	_ = upstream.Close()
	<-done
}

func (r *tunnelRelay) Close() {
	r.mu.Lock()
	if !r.closed {
		r.closed = true
		_ = r.listener.Close()
		for conn := range r.conns {
			_ = conn.Close()
		}
	}
	r.mu.Unlock()
	r.wg.Wait()
}
