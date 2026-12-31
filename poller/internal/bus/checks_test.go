package bus

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	natsserver "github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"
)

const (
	testTenant = "00000000-0000-4000-8000-0000000000a1"
	testCheck  = "00000000-0000-4000-8000-0000000000c1"
)

// checkStream is the stream the API creates for check results. The poller never creates it.
var checkStream = jetstream.StreamConfig{Name: "DEVICE_CHECKS", Subjects: []string{"device.checks.*.*"}}

// broker is a Publisher on an in-process broker that has no stream yet.
func broker(t *testing.T) *Publisher {
	t.Helper()
	s, err := natsserver.NewServer(&natsserver.Options{Host: "127.0.0.1", Port: -1, JetStream: true, StoreDir: t.TempDir()})
	if err != nil {
		t.Fatal(err)
	}
	s.Start()
	t.Cleanup(s.Shutdown)
	if !s.ReadyForConnections(5 * time.Second) {
		t.Fatal("broker not ready")
	}
	nc, err := nats.Connect(s.ClientURL())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(nc.Close)
	js, err := jetstream.New(nc)
	if err != nil {
		t.Fatal(err)
	}
	return &Publisher{nc: nc, js: js}
}

// checkPublisher is a Publisher on an in-process broker whose stream takes check results.
func checkPublisher(t *testing.T) (*Publisher, jetstream.Stream) {
	t.Helper()
	p := broker(t)
	stream, err := p.js.CreateStream(context.Background(), checkStream)
	if err != nil {
		t.Fatal(err)
	}
	return p, stream
}

// Until the API has created the stream, a result has nowhere to go. Publishing it is an
// error the caller counts, returned promptly; the result is dropped, not kept for later.
func TestPublishCheckWithNoStreamIsAPromptErrorAndNothingIsKept(t *testing.T) {
	p := broker(t)
	event := CheckResultEvent{CheckID: testCheck, TenantID: testTenant, At: "2026-12-24T10:00:00Z", State: "ok"}
	for i := 0; i < 3; i++ {
		start := time.Now()
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		err := p.PublishCheck(ctx, event)
		cancel()
		if err == nil {
			t.Fatal("a result was published although no stream takes it")
		}
		if took := time.Since(start); took > 3*time.Second {
			t.Fatalf("the refusal took %v: %v", took, err)
		}
	}
	if pending, _ := p.nc.Buffered(); pending != 0 {
		t.Fatalf("%d bytes are still waiting to be sent", pending)
	}
	stream, err := p.js.CreateStream(context.Background(), checkStream)
	if err != nil {
		t.Fatal(err)
	}
	if info, _ := stream.Info(context.Background()); info.State.Msgs != 0 {
		t.Fatalf("%d earlier results arrived once the stream existed", info.State.Msgs)
	}
	event.At = "2026-12-24T10:01:00Z"
	if err = p.PublishCheck(context.Background(), event); err != nil {
		t.Fatalf("publishing after the stream exists: %v", err)
	}
	if info, _ := stream.Info(context.Background()); info.State.Msgs != 1 {
		t.Fatalf("%d messages in the stream, want the one sent after it existed", info.State.Msgs)
	}
}

func TestPublishCheckSubjectAndPayload(t *testing.T) {
	p, stream := checkPublisher(t)
	latency := 12.5
	err := p.PublishCheck(context.Background(), CheckResultEvent{
		CheckID: testCheck, TenantID: testTenant, At: "2026-12-24T10:00:00Z", State: "ok",
		LatencyMS: &latency, Detail: map[string]any{"status": 200},
	})
	if err != nil {
		t.Fatal(err)
	}
	msg, err := stream.GetLastMsgForSubject(context.Background(), "device.checks."+testTenant+"."+testCheck)
	if err != nil {
		t.Fatal(err)
	}
	want := `{"check_id":"` + testCheck + `","tenant_id":"` + testTenant + `","at":"2026-12-24T10:00:00Z","state":"ok","latency_ms":12.5,"loss_pct":null,"detail":{"status":200}}`
	if string(msg.Data) != want {
		t.Fatalf("payload\n got %s\nwant %s", msg.Data, want)
	}

	// Latency and loss are null when unknown, never zero, and the detail is always an object.
	if err = p.PublishCheck(context.Background(), CheckResultEvent{CheckID: testCheck, TenantID: testTenant, At: "2026-12-24T10:01:00Z", State: "unsupported"}); err != nil {
		t.Fatal(err)
	}
	msg, _ = stream.GetLastMsgForSubject(context.Background(), "device.checks."+testTenant+"."+testCheck)
	var got map[string]any
	if err = json.Unmarshal(msg.Data, &got); err != nil {
		t.Fatal(err)
	}
	if v, ok := got["latency_ms"]; !ok || v != nil {
		t.Fatalf("latency_ms %v", v)
	}
	if v, ok := got["loss_pct"]; !ok || v != nil {
		t.Fatalf("loss_pct %v", v)
	}
	if detail, ok := got["detail"].(map[string]any); !ok || len(detail) != 0 {
		t.Fatalf("detail %v", got["detail"])
	}
}

func TestPublishCheckRefusesWhatWouldMisroute(t *testing.T) {
	p, stream := checkPublisher(t)
	good := CheckResultEvent{CheckID: testCheck, TenantID: testTenant, At: "2026-12-24T10:00:00Z", State: "ok"}
	for name, change := range map[string]func(*CheckResultEvent){
		"wildcard tenant":   func(e *CheckResultEvent) { e.TenantID = "*" },
		"every tenant":      func(e *CheckResultEvent) { e.TenantID = ">" },
		"dotted check":      func(e *CheckResultEvent) { e.CheckID = testTenant + "." + testCheck },
		"empty check":       func(e *CheckResultEvent) { e.CheckID = "" },
		"not an identifier": func(e *CheckResultEvent) { e.CheckID = "cmd" },
		"unknown state":     func(e *CheckResultEvent) { e.State = "down" },
		"no time":           func(e *CheckResultEvent) { e.At = "" },
		"too large":         func(e *CheckResultEvent) { e.Detail = map[string]any{"reason": strings.Repeat("x", 9000)} },
	} {
		event := good
		change(&event)
		if err := p.PublishCheck(context.Background(), event); err == nil {
			t.Errorf("%s: published", name)
		}
	}
	info, err := stream.Info(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if info.State.Msgs != 0 {
		t.Fatalf("%d messages reached the stream", info.State.Msgs)
	}
}

// The broker's own policy file decides what the poller may publish. This starts a broker
// from that file and checks the grant for check results is there and no wider than stated.
func TestBrokerPolicyLetsThePollerPublishCheckResultsOnly(t *testing.T) {
	data, err := os.ReadFile(filepath.Join("..", "..", "..", "infrastructure", "helm", "files", "nats.conf"))
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	conf := filepath.Join(dir, "tod.conf")
	if err = os.WriteFile(conf, data, 0600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("NATS_API_PASSWORD", "api-"+testCheck)
	t.Setenv("NATS_POLLER_PASSWORD", "poller-"+testCheck)
	opts, err := natsserver.ProcessConfigFile(conf)
	if err != nil {
		t.Fatal(err)
	}
	opts.Host, opts.Port, opts.HTTPPort = "127.0.0.1", -1, 0
	opts.StoreDir, opts.NoLog, opts.NoSigs = filepath.Join(dir, "data"), true, true
	s, err := natsserver.NewServer(opts)
	if err != nil {
		t.Fatal(err)
	}
	s.Start()
	t.Cleanup(s.Shutdown)
	if !s.ReadyForConnections(5 * time.Second) {
		t.Fatal("broker not ready")
	}
	denied := make(chan error, 8)
	connect := func(user string) *nats.Conn {
		nc, err := nats.Connect(s.ClientURL(), nats.UserInfo(user, user+"-"+testCheck), nats.NoReconnect(),
			nats.ErrorHandler(func(_ *nats.Conn, _ *nats.Subscription, err error) { denied <- err }))
		if err != nil {
			t.Fatal(user, err)
		}
		t.Cleanup(nc.Close)
		return nc
	}
	api, poller := connect("api"), connect("poller")
	// The API owns the stream, as it does in the product.
	apiJS, err := jetstream.New(api)
	if err != nil {
		t.Fatal(err)
	}
	stream, err := apiJS.CreateStream(context.Background(), jetstream.StreamConfig{Name: "DEVICE_CHECKS", Subjects: []string{"device.checks.*.*"}})
	if err != nil {
		t.Fatal(err)
	}
	js, err := jetstream.New(poller)
	if err != nil {
		t.Fatal(err)
	}
	p := &Publisher{nc: poller, js: js}
	event := CheckResultEvent{CheckID: testCheck, TenantID: testTenant, At: "2026-12-24T10:00:00Z", State: "ok"}
	if err = p.PublishCheck(context.Background(), event); err != nil {
		t.Fatalf("the poller could not publish a check result: %v", err)
	}
	if _, err = stream.GetLastMsgForSubject(context.Background(), "device.checks."+testTenant+"."+testCheck); err != nil {
		t.Fatalf("the result did not reach the stream: %v", err)
	}
	select {
	case err = <-denied:
		t.Fatalf("publishing a check result was refused: %v", err)
	default:
	}

	// Nothing wider: no other shape of subject, and the poller cannot read results back.
	refused := func(what string, act func() error) {
		t.Helper()
		if err := act(); err != nil {
			t.Fatal(what, err)
		}
		_ = poller.Flush()
		select {
		case err := <-denied:
			if !strings.Contains(strings.ToLower(err.Error()), "permissions violation") {
				t.Fatalf("%s: %v", what, err)
			}
		case <-time.After(2 * time.Second):
			t.Fatalf("%s was allowed", what)
		}
	}
	for _, subject := range []string{"device.checks." + testTenant, "device.checks." + testTenant + "." + testCheck + ".extra", "device.checks"} {
		refused("publish to "+subject, func() error { return poller.Publish(subject, []byte("{}")) })
	}
	refused("subscribe to check results", func() error {
		_, err := poller.SubscribeSync("device.checks.>")
		return err
	})
	refused("subscribe to one result subject", func() error {
		_, err := poller.SubscribeSync("device.checks." + testTenant + "." + testCheck)
		return err
	})
}
