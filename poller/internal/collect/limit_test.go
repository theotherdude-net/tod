package collect

import (
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestNoisyTenantDoesNotStarveAnother(t *testing.T) {
	now, rows := fixture(t)
	a, b := rows[0], rows[1]
	l := new(Limiter)
	l.Assign(assigned(t, now, rows))
	var admitted atomic.Int32
	var wg sync.WaitGroup
	for range 4 {
		wg.Go(func() {
			for range 500 {
				if l.Allow(a.TenantID.String(), a.DeviceID.String(), now) {
					admitted.Add(1)
				}
			}
		})
	}
	wg.Wait()
	if admitted.Load() != 1000 {
		t.Fatal(admitted.Load())
	}
	if !l.Allow(b.TenantID.String(), b.DeviceID.String(), now) {
		t.Fatal("quiet tenant blocked")
	}
	if l.Allow(a.TenantID.String(), b.DeviceID.String(), now.Add(time.Second)) {
		t.Fatal("wrong tenant")
	}
	l.Assign(assigned(t, now, rows))
	if l.Allow(a.TenantID.String(), a.DeviceID.String(), now) {
		t.Fatal("refresh reset the quota")
	}
	for sec, want := range []int{1000, 400, 200} {
		got := 0
		for range 1001 {
			if l.Allow(a.TenantID.String(), a.DeviceID.String(), now.Add(time.Duration(sec+1)*time.Second)) {
				got++
			}
		}
		if got != want {
			t.Errorf("second %d got %d want %d", sec+1, got, want)
		}
	}
	rows[0].Enabled = false
	l.Assign(assigned(t, now, rows))
	if l.Allow(a.TenantID.String(), a.DeviceID.String(), now.Add(5*time.Second)) {
		t.Fatal("removed device admitted")
	}
}

func TestTenantBytes(t *testing.T) {
	now, rows := fixture(t)
	l := new(Limiter)
	l.Assign(assigned(t, now, rows))
	a, b := rows[0].TenantID.String(), rows[1].TenantID.String()
	for range 4 {
		if !l.AllowBytes(a, 256<<10, now) {
			t.Fatal("below allowance")
		}
	}
	if l.AllowBytes(a, 1, now) || !l.AllowBytes(b, 1, now) || !l.AllowBytes(a, 1, now.Add(time.Second)) {
		t.Fatal("wrong byte boundary")
	}
}

func TestInputQueueBounds(t *testing.T) {
	for _, c := range []struct{ size, count int }{{1, 8192}, {8192, 2048}} {
		q := NewQueue()
		data := make([]byte, c.size)
		if q.Offer(Packet{Data: make([]byte, 8193)}) != "oversize" {
			t.Fatal("oversized input admitted")
		}
		for range c.count {
			if q.Offer(Packet{Data: data}) != "" {
				t.Fatal("early drop")
			}
		}
		data[0] = 42
		if q.Offer(Packet{Data: data}) != "overload" {
			t.Fatal("capacity exceeded")
		}
		if p := q.Take(t.Context()); p.Data[0] != 0 {
			t.Fatal("borrowed reader buffer")
		}
		if q.Offer(Packet{Data: data}) != "" {
			t.Fatal("capacity did not recover")
		}
	}
}
