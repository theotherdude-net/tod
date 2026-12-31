import { useUIStore } from '@/lib/store'
import { useEffect, useRef, useState } from 'react'
import { Terminal as TerminalIcon, Maximize2, Minimize2, X } from 'lucide-react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { remoteAccessApi } from '@/lib/api'

interface SSHTerminalProps {
    tenantId: string
    deviceId: string
    deviceName: string
    onSessionClose?: () => void
}

type State = 'closed' | 'connecting' | 'connected' | 'disconnected'

export function SSHTerminal({ tenantId, deviceId, deviceName, onSessionClose }: SSHTerminalProps) {
    const [state, setState] = useState<State>(onSessionClose ? 'connecting' : 'closed')
    const [expanded, setExpanded] = useState(!!onSessionClose)
    const closeRef = useRef(onSessionClose)
    const mode = useUIStore((s) => s.theme)
    const termRef = useRef<HTMLDivElement>(null)
    const terminalRef = useRef<Terminal | null>(null)
    useEffect(() => {
        if (terminalRef.current) terminalRef.current.options.theme = terminalColors()
    }, [mode])
    const [attempt, setAttempt] = useState(0)
    const active = state !== 'closed'

    const handleOpen = () => {
        setState('connecting')
        setAttempt(n => n + 1)
    }

    const handleDisconnect = () => {
        setState('closed')
        setExpanded(false)
        closeRef.current?.()
    }

    useEffect(() => {
        if (!active || !termRef.current) return
        let disposed = false
        let socket: WebSocket | undefined
        let resizeTimer: ReturnType<typeof setTimeout> | undefined
        const term = new Terminal({
            cursorBlink: true,
            fontFamily: 'IBM Plex Mono, monospace',
            fontSize: 14,
            scrollback: 2000,
            convertEol: true,
            theme: terminalColors(),
        })

        const fitAddon = new FitAddon()
        term.loadAddon(fitAddon)
        term.open(termRef.current)
        fitAddon.fit()

        terminalRef.current = term

        // User input → WebSocket
        term.onData((data) => {
            if (socket?.readyState === WebSocket.OPEN) {
                const encoder = new TextEncoder()
                socket.send(encoder.encode(data))
            }
        })

        // Resize → throttled WebSocket message
        term.onResize(({ cols, rows }) => {
            if (resizeTimer) clearTimeout(resizeTimer)
            resizeTimer = setTimeout(() => {
                if (socket?.readyState === WebSocket.OPEN) {
                    socket.send(JSON.stringify({ type: 'resize', cols, rows }))
                }
            }, 75)
        })

        // Refit on container resize
        const observer = new ResizeObserver(() => fitAddon.fit())
        observer.observe(termRef.current)

        const frame = requestAnimationFrame(async () => {
            try {
                const session = await remoteAccessApi.openSSH(tenantId, deviceId, term.cols, term.rows)
                if (disposed) return
                const scheme = location.protocol === 'https:' ? 'wss' : 'ws'
                const ws = new WebSocket(`${scheme}://${location.host}${session.websocket_url}`)
                socket = ws
                ws.binaryType = 'arraybuffer'
                ws.onopen = () => {
                    if (disposed) return
                    setState('connected')
                    term.focus()
                }
                ws.onmessage = ({ data }) => {
                    if (!disposed && data instanceof ArrayBuffer) term.write(new Uint8Array(data))
                }
                ws.onclose = ({ code }) => {
                    if (disposed) return
                    if (code === 1000) {
                        handleDisconnect()
                        return
                    }
                    const reason = code === 1008 ? 'Authentication failed'
                        : code === 1011 ? 'SSH session interrupted'
                        : 'Connection dropped'
                    term.write(`\r\n\x1b[31m${reason}.\x1b[0m\r\n`)
                    setState('disconnected')
                }
            } catch {
                if (disposed) return
                term.write('\r\n\x1b[31mFailed to create SSH session.\x1b[0m\r\n')
                setState('disconnected')
            }
        })

        return () => {
            disposed = true
            cancelAnimationFrame(frame)
            clearTimeout(resizeTimer)
            observer.disconnect()
            socket?.close()
            term.dispose()
            terminalRef.current = null
        }
    }, [active, attempt, tenantId, deviceId])

    if (state === 'closed') {
        return (
            <button
                onClick={handleOpen}
                className="inline-flex items-center gap-1 px-2 py-1 rounded-[var(--radius-control)] text-[10px] text-text-secondary border border-border-default hover:border-accent transition-[border-color,color] duration-[50ms]"
                title="Open SSH Terminal"
            >
                <TerminalIcon className="h-3 w-3" />
                SSH
            </button>
        )
    }

    return (
        <div className={`rounded-sm border border-border-default overflow-hidden ${expanded ? 'fixed inset-0 z-50 bg-background flex flex-col' : 'w-full sm:w-[min(48rem,75vw)]'}`}>
            <div className="flex items-center justify-between px-3 py-1.5 bg-elevated border-b border-border-default">
                <span className="text-xs font-medium text-text-primary">SSH: {deviceName}</span>
                <div className="flex gap-1">
                    {!onSessionClose && <button aria-label={expanded ? 'Restore SSH' : 'Expand SSH'} onClick={() => setExpanded(!expanded)} className="p-0.5 text-text-muted hover:text-text-secondary transition-[color] duration-[50ms]">
                        {expanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
                    </button>}
                    {state === 'disconnected' && (
                        <button onClick={handleOpen} className="px-2 py-0.5 text-[10px] rounded-[var(--radius-control)] border border-border-default text-text-secondary hover:border-accent transition-[border-color] duration-[50ms]">
                            Reconnect
                        </button>
                    )}
                    <button aria-label="Close SSH" onClick={handleDisconnect} className="p-0.5 text-text-muted hover:text-text-secondary transition-[color] duration-[50ms]">
                            <X className="h-3.5 w-3.5" />
                    </button>
                </div>
            </div>
            <div ref={termRef} className={expanded ? 'min-h-0 flex-1' : 'h-80'} tabIndex={0} />
            {state === 'connected' && (
                <div className="px-3 py-1 text-xs text-text-muted border-t">
                    SSH session active — idle timeout: 15 min
                </div>
            )}
        </div>
    )
}

function terminalColors() {
    const style = getComputedStyle(document.documentElement)
    const color = (name: string) => 'hsl(' + style.getPropertyValue(name) + ')'
    return { background: color('--panel'), foreground: color('--text-primary'), cursor: color('--accent') }
}
