package collect_test

import (
	"context"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"
	"github.com/theotherdude-net/tod/poller/internal/bus"
)

// Load the actual broker policy. Replace only the listen and storage settings.
func brokerOptions(t *testing.T, config, dir string) *server.Options {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("..", "..", "..", "infrastructure", "helm", "files", config))
	if err != nil {
		t.Fatal(err)
	}
	target := filepath.Join(dir, "tod.conf")
	if err = os.WriteFile(target, data, 0600); err != nil {
		t.Fatal(err)
	}
	if config == "nats.conf" {
		if err = os.WriteFile(filepath.Join(dir, config), data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	opts, err := server.ProcessConfigFile(target)
	if err != nil {
		t.Fatal(err)
	}
	opts.Host, opts.Port, opts.HTTPPort = "127.0.0.1", -1, 0
	opts.StoreDir, opts.NoLog, opts.NoSigs = filepath.Join(dir, "data"), true, true
	return opts
}

const (
	eventSubject = "telemetry.events.main.00000000-0000-4000-8000-000000000001.00000000-0000-4000-8000-000000000002"
	otherSubject = "telemetry.events.main.00000000-0000-4000-8000-000000000003.00000000-0000-4000-8000-000000000004"
)

func grants(t *testing.T, dir string, events ...string) {
	t.Helper()
	data, err := os.ReadFile("../../../infrastructure/helm/files/collector-grants.conf")
	if err != nil {
		t.Fatal(err)
	}
	config := strings.TrimSpace(string(data))
	if !strings.HasSuffix(config, "]") {
		t.Fatal("missing grant list")
	}
	config = strings.TrimSuffix(config, "]")
	for _, subject := range events {
		config += ", " + strconv.Quote(subject)
	}
	if err = os.WriteFile(filepath.Join(dir, "collector-grants.conf"), []byte(config+"]\n"), 0600); err != nil {
		t.Fatal(err)
	}
}

func TestCollectorBrokerBoundary(t *testing.T) {
	dir := t.TempDir()
	creds := map[string]string{}
	for _, user := range []string{"api", "poller", "collector"} {
		creds[user] = "n" + uuid.NewString()
		t.Setenv("NATS_"+strings.ToUpper(user)+"_PASSWORD", creds[user])
	}
	base := brokerOptions(t, "nats.conf", dir)
	if len(base.Users) != 2 {
		t.Fatal("unexpected user in default profile")
	}
	grants(t, dir, eventSubject, otherSubject)
	enabled := brokerOptions(t, "collector.conf", dir)
	if len(enabled.Users) != 3 {
		t.Fatal("expected three independent users")
	}
	srv, err := server.NewServer(enabled)
	if err != nil {
		t.Fatal(err)
	}
	srv.Start()
	defer srv.Shutdown()
	if !srv.ReadyForConnections(5 * time.Second) {
		t.Fatal("broker startup")
	}
	// Existing stream creation and update must work under the reduced permission list.
	u, err := url.Parse(srv.ClientURL())
	if err != nil {
		t.Fatal(err)
	}
	u.User = url.UserPassword("poller", creds["poller"])
	for range 2 {
		pub, err := bus.NewPublisher(u.String())
		if err != nil {
			t.Fatal("existing publisher failed to provision streams")
		}
		pub.Close()
	}
	denied := make(chan error, 12)
	disconnected := make(chan struct{}, 1)
	connect := func(user string) *nats.Conn {
		prefix := "_INBOX"
		if user == "collector" {
			prefix = "_TOD.main"
		}
		c, err := nats.Connect(srv.ClientURL(), nats.CustomInboxPrefix(prefix), nats.UserInfo(user, creds[user]), nats.NoReconnect(),
			nats.ErrorHandler(func(_ *nats.Conn, _ *nats.Subscription, err error) { denied <- err }),
			nats.ClosedHandler(func(_ *nats.Conn) {
				if user == "collector" {
					disconnected <- struct{}{}
				}
			}))
		if err != nil {
			t.Fatal(user, "login failed")
		}
		t.Cleanup(c.Close)
		return c
	}
	api, collector, poller := connect("api"), connect("collector"), connect("poller")
	for _, exchange := range []struct {
		from, to *nats.Conn
		subject  string
	}{
		{api, collector, "telemetry.control.main"},
		{collector, api, "telemetry.health.main"},
		{collector, api, eventSubject},
	} {
		sub, err := exchange.to.SubscribeSync(exchange.subject)
		if err != nil {
			t.Fatal(err)
		}
		if err = exchange.to.Flush(); err != nil {
			t.Fatal(err)
		}
		if err = exchange.from.Publish(exchange.subject, []byte("fixture")); err != nil {
			t.Fatal(err)
		}
		if _, err = sub.NextMsg(time.Second); err != nil {
			t.Fatal(exchange.subject, err)
		}
	}
	for _, tc := range []struct {
		client    *nats.Conn
		subject   string
		subscribe bool
	}{
		{collector, "$JS.API.STREAM.INFO.TELEMETRY_EVENTS", false},
		{collector, "telemetry.events.other.tenant.binding", false},
		{collector, "telemetry.control.main", false},
		{collector, "telemetry.control.other", true},
		{collector, "device.status.>", true},
		{poller, "$JS.API.STREAM.INFO.TELEMETRY_EVENTS", false},
	} {
		if tc.subscribe {
			_, err = tc.client.SubscribeSync(tc.subject)
		} else {
			err = tc.client.Publish(tc.subject, nil)
		}
		if err != nil {
			t.Fatal(err)
		}
		select {
		case err := <-denied:
			if !errors.Is(err, nats.ErrPermissionViolation) || !strings.Contains(err.Error(), tc.subject) {
				t.Fatal(err)
			}
		case <-time.After(time.Second):
			t.Fatal("missing denial", tc.subject)
		}
	}
	checkFilteredDelivery(t, api, collector)
	// Withdraw one grant without disconnecting or stopping the other feed.
	grants(t, dir, otherSubject)
	if err = srv.ReloadOptions(brokerOptions(t, "collector.conf", dir)); err != nil {
		t.Fatal(err)
	}
	if err = collector.Publish(eventSubject, []byte("revoked")); err != nil {
		t.Fatal(err)
	}
	select {
	case err := <-denied:
		if !errors.Is(err, nats.ErrPermissionViolation) || !strings.Contains(err.Error(), eventSubject) {
			t.Fatal(err)
		}
	case <-time.After(time.Second):
		t.Fatal("removed binding retained publish rights")
	}
	js, err := jetstream.New(collector)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), time.Second)
	defer cancel()
	if _, err = js.Publish(ctx, otherSubject, []byte("retained")); err != nil {
		t.Fatal(err)
	}
	base = brokerOptions(t, "nats.conf", dir)
	if err = srv.ReloadOptions(base); err != nil {
		t.Fatal(err)
	}
	select {
	case <-disconnected:
	case <-time.After(2 * time.Second):
		t.Fatal("collector stayed connected after removal")
	}
	if err = api.Flush(); err != nil {
		t.Fatal("API disconnected", err)
	}
	if err = poller.Flush(); err != nil {
		t.Fatal("poller disconnected", err)
	}
}

func checkFilteredDelivery(t *testing.T, api, collector *nats.Conn) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	js, err := jetstream.New(api)
	if err != nil {
		t.Fatal(err)
	}
	raw, err := js.CreateStream(ctx, jetstream.StreamConfig{Name: "TELEMETRY_RAW", Subjects: []string{"telemetry.raw.*.*.*"}, MaxAge: 24 * time.Hour, MaxBytes: 256 << 20, Storage: jetstream.FileStorage, Discard: jetstream.DiscardNew, MaxMsgsPerSubject: 1000, DiscardNewPerSubject: true})
	if err != nil {
		t.Fatal(err)
	}
	_, err = js.CreateStream(ctx, jetstream.StreamConfig{Name: "TELEMETRY_EVENTS", Subjects: []string{"telemetry.events.*.*.*"}, MaxAge: 24 * time.Hour, MaxBytes: 512 << 20, Storage: jetstream.FileStorage, Discard: jetstream.DiscardNew, MaxMsgsPerSubject: 1000, DiscardNewPerSubject: true})
	if err != nil {
		t.Fatal(err)
	}
	_, err = raw.CreatePushConsumer(ctx, jetstream.ConsumerConfig{Durable: "raw_main", FilterSubject: "telemetry.raw.main.*.*", DeliverSubject: "telemetry.delivery.main", AckPolicy: jetstream.AckExplicitPolicy, MaxDeliver: 5})
	if err != nil {
		t.Fatal(err)
	}
	sub, err := collector.SubscribeSync("telemetry.delivery.main")
	if err != nil {
		t.Fatal(err)
	}
	if err = collector.Flush(); err != nil {
		t.Fatal(err)
	}
	if _, err = js.Publish(ctx, "telemetry.raw.main.tenant.binding", []byte("fixture")); err != nil {
		t.Fatal(err)
	}
	msg, err := sub.NextMsgWithContext(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if msg.Subject != "telemetry.raw.main.tenant.binding" || string(msg.Data) != "fixture" {
		t.Fatal("invalid raw delivery")
	}
	out, err := jetstream.New(collector)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = out.Publish(ctx, eventSubject, []byte("fixture")); err != nil {
		t.Fatal(err)
	}
	if _, err = collector.RequestWithContext(ctx, msg.Reply, []byte("+ACK")); err != nil {
		t.Fatal(err)
	}
}
