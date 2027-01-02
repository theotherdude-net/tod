import { useState, useEffect, useCallback, useRef } from 'react'
import { keepXpraKeyboardFocus, xpraIframeSrc } from '@/lib/xpraIframe'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Globe, X, Loader2, RefreshCw, Maximize2, Minimize2 } from 'lucide-react'
import { refreshSession, remoteWinboxApi, type RemoteWinBoxSession } from '@/lib/api'

interface RemoteWinBoxButtonProps {
  tenantId: string
  deviceId: string
  /** Given by a caller that has its own button: start at once, and say when it is over. */
  onClosed?: () => void
}

type State = 'idle' | 'requesting' | 'connecting' | 'active' | 'closing' | 'terminated' | 'failed'

export function RemoteWinBoxButton({ tenantId, deviceId, onClosed }: RemoteWinBoxButtonProps) {
  const [state, setState] = useState<State>('idle')
  const [session, setSession] = useState<RemoteWinBoxSession | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [expanded, setExpanded] = useState(true)
  const [countdown, setCountdown] = useState<string | null>(null)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const queryClient = useQueryClient()

  // A closed display or an empty list can outlive the session in the shared cache.
  const listKey = ['remote-winbox-sessions', tenantId, deviceId]
  const listing = useQuery({
    queryKey: listKey,
    queryFn: () => remoteWinboxApi.list(tenantId, deviceId),
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
  })
  const existingSessions = listing.isFetchedAfterMount && listing.isSuccess ? listing.data : undefined

  useEffect(() => {
    if (existingSessions && state === 'idle') {
      const active = existingSessions.find(
        (s) => s.status === 'active' || s.status === 'creating',
      )
      if (active) {
        // eslint-disable-next-line react-hooks/set-state-in-effect
        setSession(active)
        setState(active.status === 'active' ? 'active' : 'connecting')
      }
    }
  }, [existingSessions, state])

  // Poll session status while connecting
  useEffect(() => {
    if (state !== 'connecting' || !session) return

    const poll = setInterval(async () => {
      try {
        const updated = await remoteWinboxApi.get(tenantId, deviceId, session.session_id)
        setSession(updated)
        if (updated.status === 'active') {
          setState('active')
        } else if (updated.status === 'failed') {
          setState('failed')
          setError('Session failed to provision')
        } else if (updated.status === 'terminated') {
          setState('terminated')
        }
      } catch {
        // ignore transient polling errors
      }
    }, 2000)

    pollRef.current = poll
    return () => clearInterval(poll)
  }, [state, session, tenantId, deviceId])

  // Countdown timer for session expiry
  useEffect(() => {
    if (state !== 'active' || !session?.expires_at) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setCountdown(null)
      return
    }

    const tick = () => {
      const remaining = Math.max(0, new Date(session.expires_at).getTime() - Date.now())
      if (remaining <= 0) {
        setCountdown('Expired')
        setState('terminated')
        return
      }
      const mins = Math.floor(remaining / 60000)
      const secs = Math.floor((remaining % 60000) / 1000)
      setCountdown(`${mins}:${secs.toString().padStart(2, '0')}`)
    }
    tick()
    const interval = setInterval(tick, 1000)
    return () => clearInterval(interval)
  }, [state, session?.expires_at])

  const createMutation = useMutation({
    mutationFn: () => remoteWinboxApi.create(tenantId, deviceId),
    onSuccess: (data) => {
      setSession(data)
      if (data.status === 'active') {
        setState('active')
      } else {
        setState('connecting')
      }
    },
    onError: (err: unknown) => {
      const e = err as { response?: { data?: { detail?: string } } }
      setState('failed')
      setError(e.response?.data?.detail || 'Failed to create session')
    },
  })

  const closeMutation = useMutation({
    mutationFn: () => {
      if (!session) throw new Error('No session')
      return remoteWinboxApi.delete(tenantId, deviceId, session.session_id)
    },
    onSuccess: () => {
      setState('idle')
      setSession(null)
      setError(null)
      queryClient.setQueryData<RemoteWinBoxSession[]>(listKey, (rows) =>
        rows?.filter((row) => row.session_id !== session?.session_id),
      )
      onClosed?.()
    },
    onError: (err: unknown) => {
      const e = err as { response?: { data?: { detail?: string } } }
      setState('failed')
      setError(e.response?.data?.detail || 'Failed to close session')
    },
  })

  const handleOpen = useCallback(() => {
    setExpanded(true)
    setState('requesting')
    setError(null)
    createMutation.mutate()
  }, [createMutation])

  // A session still open from before is taken up again. Otherwise a new one is asked for.
  const started = useRef(false)
  useEffect(() => {
    if (!onClosed || !existingSessions || started.current) return
    started.current = true
    const open = existingSessions.some((s) => s.status === 'active' || s.status === 'creating')
    if (!open) createMutation.mutate()
  }, [onClosed, existingSessions, createMutation])

  const handleClose = useCallback(() => {
    setState('closing')
    closeMutation.mutate()
  }, [closeMutation])

  const handleReset = useCallback(async () => {
    try {
      const sessions = await remoteWinboxApi.list(tenantId, deviceId)
      for (const s of sessions) {
        if (s.status === 'active' || s.status === 'creating' || s.status === 'grace') {
          await remoteWinboxApi.delete(tenantId, deviceId, s.session_id)
        }
      }
    } catch {
      // ignore cleanup errors
    }
    setState('idle')
    setSession(null)
    setError(null)
    queryClient.invalidateQueries({ queryKey: ['remote-winbox-sessions', tenantId, deviceId] })
  }, [tenantId, deviceId, queryClient])

  // The xpra client and its WebSocket go through the API's authenticated
  // session routes; see xpraIframeSrc.
  const iframeSrc = session?.session_id ? xpraIframeSrc(tenantId, deviceId, session.session_id) : null

  const listFailed = state === 'idle' && listing.isError && !listing.isFetching
  if (onClosed && (listFailed || state === 'failed' || state === 'terminated')) {
    const reason = state === 'terminated' ? 'The WinBox session ended.' : error ?? 'WinBox did not open.'
    const retry = listFailed ? () => void listing.refetch() : () => void handleReset().then(handleOpen)
    return (
      <div role="alert" className="connect-panel">
        <p>{listFailed ? 'Could not check for an open WinBox session.' : reason}</p>
        <div className="flex gap-4">
          <button type="button" className="underline" onClick={retry}>Try again</button>
          <button type="button" className="underline" onClick={onClosed}>Close</button>
        </div>
      </div>
    )
  }
  if (onClosed && (state === 'idle' || state === 'requesting' || state === 'connecting' || state === 'closing')) {
    return <p role="status" className="connect-panel">{state === 'closing' ? 'Closing WinBox…' : 'Opening WinBox. This takes a few seconds.'}</p>
  }

  // Idle / Failed / Terminated states — show button
  if (state === 'idle' || state === 'failed' || state === 'terminated') {
    return (
      <div>
        <div className="flex items-center gap-1">
          <button
            onClick={handleOpen}
            disabled={createMutation.isPending}
            className="inline-flex items-center gap-1 px-2 py-1 rounded-[var(--radius-control)] text-[10px] text-text-secondary border border-border-default hover:border-accent transition-[border-color,color] duration-[50ms] disabled:opacity-50"
            title="Open Remote WinBox (browser)"
          >
            {createMutation.isPending ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <Globe className="h-3 w-3" />
            )}
            {createMutation.isPending ? 'Starting' : 'WinBox in browser'}
          </button>
          <button
            onClick={handleReset}
            className="inline-flex items-center px-1.5 py-1 rounded-[var(--radius-control)] text-text-muted border border-border-default hover:border-accent transition-[border-color] duration-[50ms]"
            title="Reset remote sessions"
          >
            <RefreshCw className="h-3 w-3" />
          </button>
        </div>
        {state === 'failed' && error && (
          <div className="mt-2 flex items-center gap-2">
            <p className="text-sm text-error">{error}</p>
          </div>
        )}
        {state === 'terminated' && (
          <p className="mt-2 text-sm text-text-muted">Session ended</p>
        )}
      </div>
    )
  }

  // Requesting / Connecting — spinner
  if (state === 'requesting' || state === 'connecting') {
    return (
      <div className="rounded-md border p-4 space-y-2">
        <div className="flex items-center gap-2">
          <Loader2 className="h-4 w-4 animate-spin" />
          <p className="text-sm font-medium">
            {state === 'requesting' ? 'Requesting session...' : 'Provisioning WinBox container...'}
          </p>
        </div>
        <p className="text-xs text-text-muted">This may take a few seconds</p>
      </div>
    )
  }

  // Closing
  if (state === 'closing') {
    return (
      <div className="rounded-md border p-4">
        <div className="flex items-center gap-2">
          <Loader2 className="h-4 w-4 animate-spin" />
          <p className="text-sm font-medium">Closing session...</p>
        </div>
      </div>
    )
  }

  // Active — show iframe
  if (state === 'active' && iframeSrc) {
    return (
      <div
        className={
          expanded
            ? 'fixed inset-0 z-50 bg-background flex flex-col'
            : 'fixed right-4 bottom-4 z-50 flex flex-col overflow-hidden rounded-md border bg-background shadow-lg ' +
              'w-[min(60rem,80vw)] max-h-[calc(100dvh-2rem)] ' +
              'max-[831px]:w-[calc(100vw-2rem)] max-[831px]:bottom-[84px] max-[831px]:max-h-[calc(100dvh-100px)]'
        }
      >
        {/* Header bar */}
        <div className="flex shrink-0 items-center justify-between px-3 py-2 border-b bg-elevated/50">
          <div className="flex items-center gap-2">
            <Globe className="h-4 w-4 text-accent max-[400px]:hidden" />
            <span className="text-sm font-medium"><span className="max-[400px]:sr-only">Remote </span>WinBox</span>
            {countdown && (
              <span className="text-xs text-text-muted">
                Expires in {countdown}
              </span>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-1 [@media(pointer:coarse)]:[&>button]:size-11">
            <button
              onClick={() => setExpanded(!expanded)}
              className="grid place-items-center p-1.5 rounded hover:bg-accent"
              title={expanded ? 'Minimize' : 'Maximize'}
            >
              {expanded ? (
                <Minimize2 className="h-4 w-4" />
              ) : (
                <Maximize2 className="h-4 w-4" />
              )}
            </button>
            <button
              onClick={handleClose}
              disabled={closeMutation.isPending}
              className="grid place-items-center p-1.5 rounded hover:bg-accent disabled:opacity-50"
              title="Close session"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
        <WinBoxDisplay key={iframeSrc} src={iframeSrc} expanded={expanded} />
      </div>
    )
  }

  // Active but no iframe URL (missing xpra_ws_port) — show reset option
  return (
    <div className="rounded-md border p-4 space-y-2">
      <p className="text-sm text-error">Session active but display unavailable</p>
      <button
        onClick={handleReset}
        className="inline-flex items-center gap-2 px-3 py-1.5 rounded-md border border-input bg-background hover:bg-accent text-sm"
      >
        <RefreshCw className="h-3 w-3" />
        Reset
      </button>
    </div>
  )
}

// Xpra opens its own WebSocket outside the API interceptor. If sign-in expires
// during launch, refresh once and reload only the frame for this session.
export function WinBoxDisplay({ src, expanded }: { src: string; expanded: boolean }) {
  const frame = useRef<HTMLIFrameElement>(null)
  const [attempt, setAttempt] = useState(0)
  const [stalled, setStalled] = useState(false)

  // The resize button takes focus without reloading the Xpra client.
  useEffect(() => {
    const iframe = frame.current
    if (!iframe) return
    const input = iframe.contentDocument?.getElementById('pasteboard')
    if (input) {
      iframe.focus()
      input.focus()
    }
  }, [expanded])

  useEffect(() => {
    const iframe = frame.current!
    let pending = true
    const timer = setTimeout(async () => {
      if (attempt === 0) {
        try {
          await refreshSession()
          if (pending) setAttempt(1)
          return
        } catch {
          // Leave the desktop open for an explicit retry.
        }
      }
      if (pending) setStalled(true)
    }, 30000)
    const stop = keepXpraKeyboardFocus(iframe, () => {
      pending = false
      clearTimeout(timer)
      setStalled(false)
    })
    return () => {
      pending = false
      clearTimeout(timer)
      stop()
    }
  }, [attempt])

  return (
    <>
      {stalled && (
        <div role="status" className="flex items-center gap-3 p-3 text-sm">
          WinBox hasn’t connected.
          <button className="underline" onClick={() => {
            setStalled(false)
            setAttempt((n) => n + 1)
          }}>Reconnect</button>
        </div>
      )}
      <iframe
        key={attempt}
        ref={frame}
        src={src}
        className={expanded ? 'min-h-0 flex-1 w-full' : 'min-h-0 w-full h-[600px]'}
        style={{ border: 'none' }}
        allow="clipboard-read; clipboard-write"
        title="Remote WinBox Session"
      />
    </>
  )
}
