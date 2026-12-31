package collect

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"
)

func sample(now time.Time, b Binding) Record {
	site, device := b.SiteID.String(), b.DeviceID.String()
	return Record{ID: uuid.NewString(), ReceivedAt: now, TenantID: b.TenantID.String(), SiteID: &site, DeviceID: &device, BindingID: b.ID.String(), Revision: b.Revision, Match: b.Path, Source: "syslog", SourceAddress: b.Address.String(), Body: json.RawMessage(`{"message":"link up"}`)}
}

func TestBatchBounds(t *testing.T) {
	now, rows := fixture(t)
	for _, size := range []int{0, 8000} {
		b := NewBatcher("test-1", func(_ Record, why string, _ int) { t.Fatal(why) })
		for i := range 257 {
			r := sample(now, rows[0])
			if size != 0 {
				r.Body, _ = json.Marshal(strings.Repeat("x", size))
			}
			if i == 256 {
				r.Revision++
			}
			if !b.add(r, now) {
				t.Fatal("early drop", i)
			}
		}
		var total int
		for batch := b.next(now, false); batch != nil; batch = b.next(now, false) {
			var records []Record
			if json.Unmarshal(batch.data, &records) != nil || len(batch.data) > 256<<10 || len(records) > 256 || len(records) == 0 {
				t.Fatal("invalid batch")
			}
			for _, r := range records {
				if r.Revision != 1 {
					t.Fatal("mixed revisions")
				}
			}
			total += len(records)
		}
		if total == 0 || total > 256 {
			t.Fatal(total)
		}
		if b.next(now.Add(249*time.Millisecond), false) != nil {
			t.Fatal("early flush")
		}
		for batch := b.next(now.Add(250*time.Millisecond), false); batch != nil; batch = b.next(now.Add(250*time.Millisecond), false) {
			var records []Record
			if err := json.Unmarshal(batch.data, &records); err != nil {
				t.Fatal(err)
			}
			for _, r := range records {
				if r.Revision != records[0].Revision {
					t.Fatal("revision changed")
				}
			}
			total += len(records)
		}
		if total != 257 {
			t.Fatal(total)
		}
	}
}

func TestFairPublish(t *testing.T) {
	now, rows := fixture(t)
	b := NewBatcher("test-1", func(_ Record, why string, _ int) { t.Fatal(why) })
	for range 513 {
		b.add(sample(now, rows[0]), now)
	}
	b.add(sample(now, rows[1]), now)
	for _, i := range []int{0, 1, 0, 0} {
		batch := b.next(now, true)
		if batch == nil || batch.first.TenantID != rows[i].TenantID.String() {
			t.Fatal("wrong tenant order")
		}
	}
}

func assignedLimits(t *testing.T, now time.Time, rows []Binding) *Limiter {
	l := new(Limiter)
	l.Assign(assigned(t, now, rows))
	return l
}

func TestPublishFailureCounted(t *testing.T) {
	now, rows := fixture(t)
	failures, calls := 0, 0
	b := NewBatcher("test-1", func(_ Record, why string, n int) {
		if why != "publish_failed" {
			t.Fatal(why)
		}
		failures += n
	})
	r := sample(now, rows[0])
	b.Add(r)
	b.Add(sample(now, rows[0]))
	var first []byte
	b.flush(t.Context(), now, true, assignedLimits(t, now, rows), func(ctx context.Context, subject string, data []byte) error {
		if _, ok := ctx.Deadline(); !ok {
			t.Fatal("unbounded publisher")
		}
		if calls == 0 {
			first = bytes.Clone(data)
		}
		calls++
		if !bytes.Equal(first, data) || !bytes.Contains(data, []byte(r.ID)) || subject != "telemetry.events.test-1."+r.TenantID+"."+r.BindingID {
			t.Fatal("retry altered receipt")
		}
		return errors.New("offline")
	})
	if failures != 2 || calls != 3 {
		t.Fatal(failures, calls)
	}
}

func TestShutdownRecordsRemainder(t *testing.T) {
	now, rows := fixture(t)
	lost := 0
	b := NewBatcher("test-1", func(_ Record, why string, n int) {
		if why != "shutdown" {
			t.Fatal(why)
		}
		lost += n
	})
	for _, row := range rows {
		b.Add(sample(now, row))
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	b.flush(ctx, now, true, assignedLimits(t, now, rows), func(context.Context, string, []byte) error { t.Fatal("sent after cancellation"); return nil })
	if lost != 2 || b.next(now, true) != nil {
		t.Fatal(lost)
	}
}

func TestFullJetStreamSubject(t *testing.T) {
	srv, err := server.NewServer(&server.Options{Host: "127.0.0.1", Port: -1, JetStream: true, StoreDir: t.TempDir(), NoLog: true, NoSigs: true})
	if err != nil {
		t.Fatal(err)
	}
	srv.Start()
	defer srv.Shutdown()
	if !srv.ReadyForConnections(5 * time.Second) {
		t.Fatal("broker startup")
	}
	nc, err := nats.Connect(srv.ClientURL(), nats.NoReconnect())
	if err != nil {
		t.Fatal(err)
	}
	defer nc.Close()
	js, err := jetstream.New(nc)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	stream, err := js.CreateStream(ctx, jetstream.StreamConfig{Name: "TELEMETRY_EVENTS", Subjects: []string{"telemetry.events.test-1.*.*"}, MaxBytes: 512 << 20, MaxAge: 24 * time.Hour, MaxMsgsPerSubject: 1000, Discard: jetstream.DiscardNew, DiscardNewPerSubject: true, Storage: jetstream.FileStorage})
	if err != nil {
		t.Fatal(err)
	}
	now, rows := fixture(t)
	var dropped int
	b := NewBatcher("test-1", func(r Record, why string, n int) {
		if r.TenantID != rows[0].TenantID.String() || why != "publish_failed" {
			t.Fatal(why)
		}
		dropped += n
	})
	send := func(ctx context.Context, sub string, data []byte) error {
		_, err := js.Publish(ctx, sub, data)
		return err
	}
	limit := assignedLimits(t, now, rows)
	for i := range 1002 {
		row := rows[0]
		if i == 1001 {
			row = rows[1]
		}
		b.Add(sample(now, row))
		b.flush(ctx, now, true, limit, send)
	}
	info, err := stream.Info(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if dropped != 1 || info.State.Msgs != 1001 {
		t.Fatal(dropped, info.State.Msgs)
	}
}

func TestOutboxReservesRoomForOtherTenants(t *testing.T) {
	now, rows := fixture(t)
	for _, size := range []int{0, 8000} {
		drops := 0
		b := NewBatcher("test-1", func(r Record, why string, n int) {
			if why != "overload" || r.TenantID != rows[0].TenantID.String() {
				t.Fatal(why)
			}
			drops += n
		})
		r := sample(now, rows[0])
		if size > 0 {
			r.Body, _ = json.Marshal(strings.Repeat("x", size))
		}
		for range 2049 {
			if !b.add(r, now) {
				break
			}
		}
		if drops != 1 || b.count > 2048 || b.bytes > 4<<20 {
			t.Fatal("outbox allowed one tenant to exhaust capacity")
		}
		if !b.add(sample(now, rows[1]), now) {
			t.Fatal("no room for second tenant")
		}
	}
}

func TestFlushAndDrain(t *testing.T) {
	now, rows := fixture(t)
	limit := new(Limiter)
	limit.Assign(assigned(t, now, rows))
	sent := make(chan int, 2)
	dropped := make(chan string, 2)
	batcher := NewBatcher("test-1", func(_ Record, reason string, _ int) { dropped <- reason })
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	done := make(chan struct{})
	go func() {
		defer close(done)
		batcher.Run(ctx, limit, func(_ context.Context, _ string, data []byte) error {
			var records []Record
			if err := json.Unmarshal(data, &records); err != nil {
				return err
			}
			sent <- len(records)
			return nil
		})
	}()
	batcher.Add(sample(now, rows[0]))
	select {
	case n := <-sent:
		if n != 1 {
			t.Fatal(n)
		}
	case <-time.After(time.Second):
		t.Fatal("partial batch never published")
	}
	batcher.Add(sample(now, rows[1]))
	cancel()
	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("shutdown stalled")
	}
	if len(sent) != 1 || len(dropped) != 0 {
		t.Fatal("partial batch lost during shutdown")
	}
	if batcher.Add(sample(now, rows[1])) || <-dropped != "shutdown" {
		t.Fatal("admitted after shutdown")
	}
}

func BenchmarkBatch(b *testing.B) {
	now, rows := fixture(b)
	r := sample(now, rows[0])
	batcher := NewBatcher("test-1", func(_ Record, why string, _ int) { b.Fatal(why) })
	b.ReportAllocs()
	b.ResetTimer()
	for range b.N {
		batcher.add(r, now)
		batcher.next(now, false)
	}
}
