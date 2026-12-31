package collect

import (
	"context"
	"encoding/json"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"
)

// An agent batch travels the provisioned work queue, is verified against the
// assignment and acknowledged, which frees its subject slot.
func TestCollectorConsumesAgentBatches(t *testing.T) {
	srv, err := server.NewServer(&server.Options{Host: "127.0.0.1", Port: -1, JetStream: true, StoreDir: t.TempDir(), NoLog: true, NoSigs: true})
	if err != nil {
		t.Fatal(err)
	}
	srv.Start()
	defer srv.Shutdown()
	if !srv.ReadyForConnections(5 * time.Second) {
		t.Fatal("broker")
	}
	api, err := nats.Connect(srv.ClientURL())
	if err != nil {
		t.Fatal(err)
	}
	defer api.Close()
	js, err := jetstream.New(api)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	events, err := js.CreateStream(ctx, jetstream.StreamConfig{Name: "TELEMETRY_EVENTS", Subjects: []string{"telemetry.events.main.*.*"}})
	if err != nil {
		t.Fatal(err)
	}
	raw, err := js.CreateStream(ctx, jetstream.StreamConfig{Name: "TELEMETRY_RAW", Subjects: []string{"telemetry.raw.*.*.*"},
		Retention: jetstream.WorkQueuePolicy, Discard: jetstream.DiscardNew, MaxMsgsPerSubject: 1000, DiscardNewPerSubject: true})
	if err != nil {
		t.Fatal(err)
	}
	if _, err = raw.CreatePushConsumer(ctx, jetstream.ConsumerConfig{Durable: "raw_main", FilterSubject: "telemetry.raw.main.*.*",
		DeliverSubject: "telemetry.delivery.main", AckPolicy: jetstream.AckExplicitPolicy, MaxDeliver: 5, MaxAckPending: 128}); err != nil {
		t.Fatal(err)
	}
	// Confirm every health frame so shutdown can finish.
	if _, err = api.Subscribe("telemetry.health.main", func(m *nats.Msg) {
		var report struct {
			Boot uuid.UUID `json:"boot_id"`
			Seq  int
		}
		if json.Unmarshal(m.Data, &report) == nil {
			data, _ := json.Marshal(map[string]any{"boot_id": report.Boot, "ack": report.Seq})
			_ = api.Publish("telemetry.control.main", data)
		}
	}); err != nil {
		t.Fatal(err)
	}
	nc, err := nats.Connect(srv.ClientURL(), nats.CustomInboxPrefix("_TOD.main"))
	if err != nil {
		t.Fatal(err)
	}
	defer nc.Close()
	c := NewControl(time.Now())
	in := NewIngress(c, func(_ string, _ []byte, _ time.Time) (json.RawMessage, string) {
		return json.RawMessage(`{"message":"fixture"}`), ""
	})
	run, stop := context.WithCancel(ctx)
	defer stop()
	done := make(chan error, 1)
	go func() { done <- in.Run(run, nc, nil, nil) }()

	_, rows := fixture(t)
	b := rows[0]
	b.Listener = uuid.NewString()
	now := time.Now().UTC()
	snapshot, _ := json.Marshal(map[string]any{"collector": "main", "issued": now, "expires": now.Add(time.Minute), "bindings": []Binding{b}, "limits": limits{200, 2000, 1000, tenantBytes}})
	for c.Sources.Load() == nil {
		if ctx.Err() != nil {
			t.Fatal("no sources")
		}
		_ = api.Publish("telemetry.control.main", snapshot)
		time.Sleep(20 * time.Millisecond)
	}
	subject, good := rawMessage(b, now.Add(-time.Hour), nil)
	_, forged := rawMessage(b, now, func(m map[string]any) { m["site_id"] = uuid.NewString() })
	for _, data := range [][]byte{forged, good} {
		if _, err = js.Publish(ctx, subject, data); err != nil {
			t.Fatal(err)
		}
	}
	for {
		stored, err := events.Info(ctx)
		if err != nil {
			t.Fatal(err)
		}
		waiting, err := raw.Info(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if stored.State.Msgs == 1 && waiting.State.Msgs == 0 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	msg, err := events.GetMsg(ctx, 1)
	if err != nil {
		t.Fatal(err)
	}
	var got []Record
	if json.Unmarshal(msg.Data, &got) != nil || len(got) != 2 || got[0].Match != "agent" || got[0].TenantID != b.TenantID.String() ||
		msg.Subject != "telemetry.events.main."+b.TenantID.String()+"."+b.ID.String() {
		t.Fatalf("wrong agent publication %s %+v", msg.Subject, got)
	}
	stop()
	select {
	case err = <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-ctx.Done():
		t.Fatal("drain timeout")
	}
}
