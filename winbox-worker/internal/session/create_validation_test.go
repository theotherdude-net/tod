package session

import (
	"errors"
	"net"
	"testing"
	"time"
)

func TestCreateSessionRejectsMissingCapability(t *testing.T) {
	m := newTestManager(t, time.Second, "sleep 30", &fakeStatus{}, nil)
	_, err := m.CreateSession(t.Context(), CreateRequest{TunnelHost: "127.0.0.1", TunnelPort: 1})
	if !errors.Is(err, ErrInvalidCapability) || m.SessionCount() != 0 {
		t.Fatalf("missing capability result: %v, sessions: %d", err, m.SessionCount())
	}
}

func TestTerminatingSessionClosesLoopbackRelay(t *testing.T) {
	m := newTestManager(t, time.Second, "sleep 30", &fakeStatus{}, nil)
	id := mustCreate(t, m)
	m.mu.Lock()
	relay := m.sessions[id].relay
	m.mu.Unlock()
	address := relay.Addr().String()
	if err := m.TerminateSession(id); err != nil {
		t.Fatal(err)
	}
	if conn, err := net.DialTimeout("tcp", address, 100*time.Millisecond); err == nil {
		_ = conn.Close()
		t.Fatal("relay remained open after termination")
	}
}

// A second create with an id that is already tracked must be refused, not
// silently replace the first session (which would orphan its process tree,
// display and port, and make the first process's exit watcher kill the
// second session).
func TestCreateSessionRejectsDuplicateID(t *testing.T) {
	fake := &fakeStatus{}
	m := newTestManager(t, time.Second, "sleep 30", fake, nil)
	t.Cleanup(func() {
		if err := m.TerminateSession("dup"); err != nil {
			t.Error(err)
		}
	})

	first, err := m.CreateSession(t.Context(), CreateRequest{SessionID: "dup", TunnelHost: "127.0.0.1", TunnelPort: 1, AccessToken: testAccessToken, Username: "u", Password: "p"})
	if err != nil {
		t.Fatalf("first create: %v", err)
	}
	_, err = m.CreateSession(t.Context(), CreateRequest{SessionID: "dup", TunnelHost: "127.0.0.1", TunnelPort: 1, AccessToken: testAccessToken, Username: "u", Password: "p"})
	if !errors.Is(err, ErrDuplicateSession) {
		t.Fatalf("second create with the same id: got %v, want ErrDuplicateSession", err)
	}

	st, ok := m.GetSession("dup")
	if ok != nil || st.WSPort != first.XpraWSPort {
		t.Fatalf("original session was disturbed: %#v, %v", st, ok)
	}
	if m.SessionCount() != 1 {
		t.Fatalf("session count %d, want 1", m.SessionCount())
	}
}

func TestCreateSessionRejectsUnsafeID(t *testing.T) {
	fake := &fakeStatus{}
	m := newTestManager(t, time.Second, "sleep 30", fake, nil)
	for _, id := range []string{"../../etc", "a b", "x/y", string(make([]byte, 65))} {
		_, err := m.CreateSession(t.Context(), CreateRequest{SessionID: id, TunnelHost: "127.0.0.1", TunnelPort: 1, AccessToken: testAccessToken, Username: "u", Password: "p"})
		if !errors.Is(err, ErrInvalidSessionID) {
			t.Fatalf("id %q: got %v, want ErrInvalidSessionID", id, err)
		}
	}
	if m.SessionCount() != 0 {
		t.Fatalf("rejected ids left %d sessions behind", m.SessionCount())
	}
}

// Capacity is a typed error so the HTTP layer does not have to match on
// message text.
func TestCreateSessionCapacityIsTyped(t *testing.T) {
	fake := &fakeStatus{}
	m := newTestManager(t, time.Second, "sleep 30", fake, nil)
	m.cfg.MaxSessions = 0
	_, err := m.CreateSession(t.Context(), CreateRequest{TunnelHost: "127.0.0.1", TunnelPort: 1, AccessToken: testAccessToken, Username: "u", Password: "p"})
	if !errors.Is(err, ErrCapacity) {
		t.Fatalf("got %v, want ErrCapacity", err)
	}
}
