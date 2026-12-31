package collect

import (
	"context"
	"encoding/json"
	"net"
	"net/netip"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"
)

func TestCollectorProcess(t *testing.T) {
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
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	stream, err := js.CreateStream(ctx, jetstream.StreamConfig{Name: "TELEMETRY_EVENTS", Subjects: []string{"telemetry.events.main.*.*"}})
	if err != nil {
		t.Fatal(err)
	}
	health, err := api.SubscribeSync("telemetry.health.main")
	if err != nil {
		t.Fatal(err)
	}
	if err = api.Flush(); err != nil {
		t.Fatal(err)
	}
	nc, err := nats.Connect(srv.ClientURL(), nats.CustomInboxPrefix("_TOD.main"))
	if err != nil {
		t.Fatal(err)
	}
	defer nc.Close()
	sock, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer sock.Close()
	tracked, err := Track(sock, "syslog")
	if err != nil {
		t.Fatal(err)
	}
	c := NewControl(time.Now())
	in := NewIngress(c, func(_ string, _ []byte, _ time.Time) (json.RawMessage, string) {
		return json.RawMessage(`{"message":"fixture"}`), ""
	})
	run, stop := context.WithCancel(ctx)
	defer stop()
	done := make(chan error, 1)
	go func() {
		done <- in.Run(run, nc, []*Socket{tracked}, func(ip netip.Addr) bool { return ip.IsLoopback() })
	}()
	first, err := health.NextMsgWithContext(ctx)
	if err != nil {
		t.Fatal(err)
	}
	// Lose the first acknowledgment. The retry must be identical.
	retry, err := health.NextMsgWithContext(ctx)
	if err != nil || string(first.Data) != string(retry.Data) {
		t.Fatal("retry", err)
	}
	ack := func(m *nats.Msg) {
		var report struct {
			Boot uuid.UUID `json:"boot_id"`
			Seq  int
		}
		if err := json.Unmarshal(m.Data, &report); err != nil {
			t.Fatal(err)
		}
		data, _ := json.Marshal(map[string]any{"boot_id": report.Boot, "ack": report.Seq})
		if err := api.Publish("telemetry.control.main", data); err != nil {
			t.Fatal(err)
		}
	}
	ack(retry)
	_, rows := fixture(t)
	b := rows[0]
	b.Path, b.Listener = "local", "syslog"
	now := time.Now().UTC()
	data, _ := json.Marshal(map[string]any{"collector": "main", "issued": now, "expires": now.Add(time.Minute), "bindings": []Binding{b}, "limits": limits{200, 2000, 1000, tenantBytes}})
	if err := api.Publish("telemetry.control.main", data); err != nil {
		t.Fatal(err)
	}
	for c.Sources.Load() == nil {
		if ctx.Err() != nil {
			t.Fatal("no sources")
		}
		time.Sleep(time.Millisecond)
	}
	if _, err = sock.WriteToUDP([]byte("not an event"), sock.LocalAddr().(*net.UDPAddr)); err != nil {
		t.Fatal(err)
	}
	p := Packet{Data: []byte("fixture"), ID: uuid.New(), ReceivedAt: time.Now().UTC(), Address: b.Address, Path: Path{Collector: "main", Kind: "local", Listener: "syslog", Protocol: "syslog", Verified: true}}
	if why := in.Queue.Offer(p); why != "" {
		t.Fatal(why)
	}
	for {
		info, err := stream.Info(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if info.State.Msgs == 1 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	msg, err := stream.GetMsg(ctx, 1)
	if err != nil {
		t.Fatal(err)
	}
	var got []Record
	if json.Unmarshal(msg.Data, &got) != nil || len(got) != 1 || got[0].ID != p.ID.String() {
		t.Fatal("wrong ID")
	}
	stop()
	last, err := health.NextMsgWithContext(ctx)
	if err != nil {
		t.Fatal(err)
	}
	var report struct{ Unmatched []unknownCount }
	if json.Unmarshal(last.Data, &report) != nil || len(report.Unmatched) != 1 || report.Unmatched[0].Reason != "hidden" {
		t.Fatal("missing final hidden sender count")
	}
	ack(last)
	select {
	case err = <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-ctx.Done():
		t.Fatal("drain timeout")
	}
}
