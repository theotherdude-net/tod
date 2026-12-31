package main

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/theotherdude-net/tod/winbox-worker/internal/session"
)

// envIntSource reports which setting supplied the value for startup logging.
func envIntSource(key string, def int) (int, string) {
	if v := os.Getenv(key); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			return n, key
		}
		slog.Warn("ignoring non-numeric env var, using default", "var", key, "value", v, "default", def)
	}
	return def, "default"
}

// envIntAliased prefers the canonical name and warns when using the legacy alias.
func envIntAliased(canonical, alias string, def int) (int, string) {
	if os.Getenv(canonical) != "" {
		if os.Getenv(alias) != "" {
			slog.Warn("both env var spellings set, using canonical",
				"canonical", canonical, "alias", alias)
		}
		return envIntSource(canonical, def)
	}
	if os.Getenv(alias) != "" {
		slog.Warn("deprecated env var spelling, prefer the canonical name",
			"alias", alias, "canonical", canonical)
		return envIntSource(alias, def)
	}
	return def, "default"
}

// envLogLevel accepts mixed case and warns on unknown levels.
func envLogLevel(key string, def slog.Level) (slog.Level, string) {
	v := os.Getenv(key)
	if v == "" {
		return def, "default"
	}
	switch strings.ToLower(strings.TrimSpace(v)) {
	case "debug":
		return slog.LevelDebug, key
	case "info":
		return slog.LevelInfo, key
	case "warn":
		return slog.LevelWarn, key
	case "error":
		return slog.LevelError, key
	}
	slog.Warn("ignoring unrecognised log level, using default",
		"var", key, "value", v, "default", def.String())
	return def, "default"
}

func envStr(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func main() {
	// Start at Info so the effective-config line below is always emitted —
	// even under LOG_LEVEL=error — then apply the configured level. That
	// line is what makes an ignored knob self-revealing; it must not be
	// suppressible by the very knob it reports on.
	logLevelVar := new(slog.LevelVar)
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{
		Level: logLevelVar,
	})))

	logLevel, logLevelSource := envLogLevel("LOG_LEVEL", slog.LevelInfo)
	idleTimeout, idleSource := envIntAliased("IDLE_TIMEOUT_SECONDS", "IDLE_TIMEOUT", 600)
	maxLifetime, lifetimeSource := envIntAliased("MAX_LIFETIME_SECONDS", "MAX_LIFETIME", 7200)
	maxSessions, sessionsSource := envIntSource("MAX_CONCURRENT_SESSIONS", 10)
	graceSeconds, graceSource := envIntSource("DISCONNECT_GRACE_SECONDS", 30)
	// How long a session may wait for its FIRST client before being
	// reclaimed (the user never opened the tab). Distinct from the
	// disconnect grace above, which only applies after a client was seen.
	firstConnectSeconds, firstConnectSource := envIntSource("FIRST_CONNECT_TIMEOUT_SECONDS", 300)

	cfg := session.Config{
		MaxSessions:         maxSessions,
		DisplayMin:          100,
		DisplayMax:          119,
		WSPortMin:           10100,
		WSPortMax:           10119,
		IdleTimeout:         idleTimeout,
		MaxLifetime:         maxLifetime,
		GracePeriod:         time.Duration(graceSeconds) * time.Second,
		FirstConnectTimeout: time.Duration(firstConnectSeconds) * time.Second,
		WinBoxPath:          envStr("WINBOX_PATH", "/opt/winbox/WinBox"),
		BindAddr:            envStr("BIND_ADDR", "0.0.0.0"),
	}

	listenAddr := envStr("LISTEN_ADDR", ":9090")

	// Shared secret presented by the API on every control request.  The
	// control API creates sessions with device credentials and terminates
	// them, and it is reachable by every container on the network, so it
	// does not run without one.
	workerToken := os.Getenv("WINBOX_WORKER_TOKEN")
	if workerToken == "" {
		slog.Error("WINBOX_WORKER_TOKEN is not set; refusing to start without a control-API secret")
		os.Exit(1)
	}

	// Log the effective values and where each came from, so a knob that is not
	// taking effect is visible in the logs instead of silently ignored. Every
	// env var the worker consumes appears here; a knob missing from this line
	// is a knob that can silently die again.
	slog.Info("worker config",
		"idle_timeout_seconds", cfg.IdleTimeout, "idle_timeout_source", idleSource,
		"max_lifetime_seconds", cfg.MaxLifetime, "max_lifetime_source", lifetimeSource,
		"max_concurrent_sessions", cfg.MaxSessions, "max_sessions_source", sessionsSource,
		"disconnect_grace_seconds", graceSeconds, "disconnect_grace_source", graceSource,
		"first_connect_timeout_seconds", firstConnectSeconds, "first_connect_timeout_source", firstConnectSource,
		"log_level", logLevel.String(), "log_level_source", logLevelSource,
		"winbox_path", cfg.WinBoxPath,
		"bind_addr", cfg.BindAddr,
		"listen_addr", listenAddr,
		"worker_token_set", true,
	)
	logLevelVar.Set(logLevel)

	mgr := session.NewManager(cfg)
	mgr.CleanupOrphans()

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go mgr.RunCleanupLoop(ctx)
	// The worker is PID 1 in the shipped container: orphaned corpses
	// (crashed sessions' Xvfb above all) reparent to us and nothing else
	// will ever reap them.
	go session.RunOrphanReaper(ctx)

	handler := buildHandler(mgr, cfg, workerToken)

	srv := &http.Server{
		Addr:         listenAddr,
		Handler:      handler,
		ReadTimeout:  10 * time.Second,
		WriteTimeout: session.StartupTimeout + 15*time.Second, // allow process cleanup before replying
	}

	go func() {
		sigCh := make(chan os.Signal, 1)
		signal.Notify(sigCh, syscall.SIGTERM, syscall.SIGINT)
		<-sigCh
		slog.Info("shutting down worker")
		cancel()

		for _, s := range mgr.ListSessions() {
			if err := mgr.TerminateSession(s.WorkerSessionID); err != nil {
				slog.Warn("session cleanup failed during shutdown", "err", err)
			}
		}

		shutdownCtx, shutdownCancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer shutdownCancel()
		if err := srv.Shutdown(shutdownCtx); err != nil {
			slog.Error("worker shutdown failed", "err", err)
		}
	}()

	slog.Info("winbox-worker starting", "addr", listenAddr, "max_sessions", cfg.MaxSessions)
	if err := srv.ListenAndServe(); err != http.ErrServerClosed {
		slog.Error("server error", "err", err)
		os.Exit(1)
	}
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	if err := json.NewEncoder(w).Encode(v); err != nil {
		slog.Debug("response write failed", "err", err)
	}
}

// maxCreateBody bounds a create request; a real one is a few hundred bytes.
const maxCreateBody = 64 << 10

// buildHandler wires the control API.  Every route except /healthz requires
// the shared secret in X-Worker-Token.
func buildHandler(mgr *session.Manager, cfg session.Config, token string) http.Handler {
	mux := http.NewServeMux()

	mux.HandleFunc("POST /sessions", func(w http.ResponseWriter, r *http.Request) {
		r.Body = http.MaxBytesReader(w, r.Body, maxCreateBody)
		var req session.CreateRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, session.ErrorResponse{Error: "invalid request body"})
			return
		}
		if err := validateCreate(req); err != nil {
			writeJSON(w, http.StatusBadRequest, session.ErrorResponse{Error: err.Error()})
			return
		}

		resp, err := mgr.CreateSession(r.Context(), req)
		req.Username = ""
		req.Password = ""
		req.AccessToken = ""

		if err != nil {
			slog.Error("create session failed", "error_type", fmt.Sprintf("%T", err))
			switch {
			case errors.Is(err, session.ErrCapacity):
				writeJSON(w, http.StatusServiceUnavailable, session.ErrorResponse{
					Error:       "capacity",
					MaxSessions: cfg.MaxSessions,
				})
			case errors.Is(err, session.ErrDuplicateSession):
				writeJSON(w, http.StatusConflict, session.ErrorResponse{Error: "session id already exists"})
			case errors.Is(err, session.ErrInvalidSessionID):
				writeJSON(w, http.StatusBadRequest, session.ErrorResponse{Error: "invalid session id"})
			default:
				writeJSON(w, http.StatusInternalServerError, session.ErrorResponse{Error: "launch failed"})
			}
			return
		}

		writeJSON(w, http.StatusCreated, resp)
	})

	mux.HandleFunc("DELETE /sessions/{id}", func(w http.ResponseWriter, r *http.Request) {
		id := r.PathValue("id")
		if err := mgr.TerminateSession(id); err != nil {
			writeJSON(w, http.StatusInternalServerError, session.ErrorResponse{Error: "session cleanup failed"})
			return
		}
		writeJSON(w, http.StatusOK, map[string]string{"status": "terminated"})
	})

	mux.HandleFunc("GET /sessions/{id}", func(w http.ResponseWriter, r *http.Request) {
		id := r.PathValue("id")
		resp, err := mgr.GetSession(id)
		if err != nil {
			writeJSON(w, http.StatusNotFound, session.ErrorResponse{Error: "not found"})
			return
		}
		writeJSON(w, http.StatusOK, resp)
	})

	mux.HandleFunc("GET /sessions", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, mgr.ListSessions())
	})

	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{
			"status":              "ok",
			"sessions":            mgr.SessionCount(),
			"capacity":            cfg.MaxSessions,
			"available":           cfg.MaxSessions - mgr.SessionCount(),
			"xpra_query_failures": session.XpraQueryFailureCount(),
			// Per-reason termination counters: alert on abnormal reasons
			// (grace_expired, never_connected, worker_failure, max_lifetime)
			// rather than inferring leaks from the bare session count.
			"terminations": mgr.TerminationCounts(),
		})
	})

	return authMiddleware(token, mux)
}

// validateCreate rejects requests the manager would otherwise act on blindly.
func validateCreate(req session.CreateRequest) error {
	if req.SessionID != "" && !session.ValidSessionID(req.SessionID) {
		return errors.New("invalid session id")
	}
	if strings.TrimSpace(req.TunnelHost) == "" {
		return errors.New("tunnel_host is required")
	}
	if req.TunnelPort < 1 || req.TunnelPort > 65535 {
		return errors.New("tunnel_port must be 1-65535")
	}
	if !session.ValidTunnelCapability(req.AccessToken) {
		return errors.New("invalid tunnel capability")
	}
	if req.IdleTimeoutSec < 0 || req.MaxLifetimeSec < 0 {
		return errors.New("timeouts must not be negative")
	}
	if req.IdleTimeoutSec > maxTimeoutSeconds || req.MaxLifetimeSec > maxTimeoutSeconds {
		return errors.New("timeouts must not exceed 30 days")
	}
	return nil
}

// maxTimeoutSeconds bounds the per-session timeouts well below the point where
// seconds*time.Second overflows time.Duration.
const maxTimeoutSeconds = 30 * 24 * 60 * 60

// authMiddleware requires the shared secret on every route except /healthz,
// which the container healthcheck polls.
func authMiddleware(token string, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if strings.HasPrefix(r.URL.Path, "/healthz") {
			next.ServeHTTP(w, r)
			return
		}
		got := r.Header.Get("X-Worker-Token")
		if got == "" || subtle.ConstantTimeCompare([]byte(got), []byte(token)) != 1 {
			slog.Warn("control request rejected: bad or missing X-Worker-Token", "path", r.URL.Path, "remote", r.RemoteAddr)
			writeJSON(w, http.StatusUnauthorized, session.ErrorResponse{Error: "unauthorized"})
			return
		}
		next.ServeHTTP(w, r)
	})
}
