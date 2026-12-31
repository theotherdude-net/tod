package collect

import (
	"context"
	"errors"
	"log/slog"
	"net/netip"
	"sync"
	"time"

	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"
)

// Run owns the sockets and readers. Keep the control subscription alive
// through the last health confirmation, even when UDP admission has stopped.
func (in *Ingress) Run(ctx context.Context, nc *nats.Conn, sockets []*Socket, hidden func(netip.Addr) bool) error {
	js, err := jetstream.New(nc)
	if err != nil {
		return err
	}
	sub, err := nc.Subscribe("telemetry.control.main", func(msg *nats.Msg) {
		in.control.Apply(msg.Data, time.Now())
	})
	if err != nil {
		return err
	}
	defer sub.Unsubscribe()
	if err = sub.SetPendingLimits(8, 2<<20); err != nil {
		return err
	}
	// Agent batches from the API. Acknowledge once every record is queued or
	// counted, which frees the subject slot for the next request.
	raw, err := nc.Subscribe("telemetry.delivery.main", func(msg *nats.Msg) {
		in.Raw(msg.Subject, msg.Data)
		_ = msg.Ack()
	})
	if err != nil {
		return err
	}
	defer raw.Unsubscribe()
	if err = raw.SetPendingLimits(128, 64<<20); err != nil {
		return err
	}
	if err = nc.FlushTimeout(5 * time.Second); err != nil {
		return err
	}

	var workers, readers, background, reporting sync.WaitGroup
	failed := make(chan error, len(sockets))
	for range 4 {
		workers.Go(func() { in.Worker(context.Background()) })
	}
	for _, s := range sockets {
		readers.Go(func() {
			if err := in.Read(s, hidden); err != nil {
				failed <- err
			}
		})
	}
	active, stop := context.WithCancel(context.Background())
	defer stop()
	h := in.control.Health
	send := func(ctx context.Context, subject string, data []byte) error {
		if !nc.IsConnected() {
			return nats.ErrDisconnected
		}
		_, err := js.Publish(ctx, subject, data)
		return err
	}
	background.Go(func() { in.Out.Run(active, &in.control.Limit, send) })
	if in.Flows != nil {
		background.Go(func() { in.Flows.Run(active, send, h.Drop) })
	}
	reportCtx, stopReports := context.WithCancel(context.Background())
	defer stopReports()
	reporting.Go(func() {
		ticker := time.NewTicker(time.Minute)
		defer ticker.Stop()
		for {
			if err := h.Sample(sockets); err != nil {
				slog.Warn("Socket drop accounting unavailable")
			}
			if !h.send(reportCtx, nc) {
				return
			}
			select {
			case <-reportCtx.Done():
				return
			case <-ticker.C:
			}
		}
	})
	select {
	case <-ctx.Done():
	case err = <-failed:
	}
	stopReports()
	reporting.Wait()
	_ = h.Sample(sockets)
	for _, s := range sockets {
		_ = s.Conn.Close()
	}
	readers.Wait()
	close(in.Queue.packets)
	workers.Wait()
	stop()
	background.Wait()
	// At most one in-flight frame and one set of subsequent deltas.
	final, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	h.mu.Lock()
	retry := h.pending != nil
	h.mu.Unlock()
	if !h.send(final, nc) || (retry && !h.send(final, nc)) {
		return errors.New("final collector counts unconfirmed")
	}
	return err
}

func (h *Health) send(ctx context.Context, nc *nats.Conn) bool {
	data := h.Frame()
	h.mu.Lock()
	confirmed := h.confirmed
	h.mu.Unlock()
	for delay := time.Second; ctx.Err() == nil; delay = min(delay*2, 30*time.Second) {
		if nc.IsConnected() {
			_ = nc.Publish("telemetry.health.main", data)
		}
		select {
		case <-confirmed:
			return true
		case <-ctx.Done():
			return false
		case <-time.After(delay):
		}
	}
	return false
}
