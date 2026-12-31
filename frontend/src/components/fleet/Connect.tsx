import { lazy, Suspense, useState } from 'react'
import { Check, ChevronDown } from 'lucide-react'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ErrorBoundary } from '@/components/ui/error-boundary'
import { RemoteWinBoxButton } from './RemoteWinBoxButton'

const SSHTerminal = lazy(async () => ({ default: (await import('./SSHTerminal')).SSHTerminal }))

const WAYS = {
  'winbox-browser': { name: 'WinBox', where: 'Opens here in the browser' },
  ssh: { name: 'SSH', where: 'A terminal in the browser' },
} as const
type Way = keyof typeof WAYS

const KEY = 'tod-connect-method'
function lastUsed(offered: Way[]): Way {
  try {
    const kept = localStorage.getItem(KEY) as Way | null
    if (kept && offered.includes(kept)) return kept
  } catch {
    // No store in this browser: the usual first choice.
  }
  return offered[0]
}
function remember(way: Way) {
  try {
    localStorage.setItem(KEY, way)
  } catch {
    // No store in this browser: nothing is remembered.
  }
}

/** One button that connects the way used last, with the other ways beside it. */
export function Connect({ tenantId, deviceId, deviceName, winbox = true }: {
  tenantId: string
  deviceId: string
  deviceName: string
  /** False for a router that has not reported a version, where WinBox cannot be offered. */
  winbox?: boolean
}) {
  const offered: Way[] = winbox ? ['winbox-browser', 'ssh'] : ['ssh']
  const [way, setWay] = useState(() => lastUsed(offered))
  const [open, setOpen] = useState<Way | null>(null)
  const chosen = offered.includes(way) ? way : offered[0]

  const connect = (next: Way) => {
    remember(next)
    setWay(next)
    setOpen(next)
  }
  const close = () => setOpen(null)
  const target = { tenantId, deviceId }

  return (
    <div role="group" aria-label="Connect" className="connect">
      <button type="button" className="connect-main" onClick={() => connect(chosen)}
        title={`${WAYS[chosen].name}: ${WAYS[chosen].where.toLowerCase()}`}>
        {WAYS[chosen].name}
      </button>
      {offered.length > 1 && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className="connect-more" aria-label="Other ways to connect">
              <ChevronDown size={16} aria-hidden />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="min-w-60">
            {offered.map((id) => (
              <DropdownMenuItem key={id} onSelect={() => connect(id)} className="flex items-center gap-3">
                <span className="flex-1">
                  {WAYS[id].name}
                  <small className="block text-text-muted">{WAYS[id].where}</small>
                </span>
                {id === chosen && <Check size={15} aria-label="Used last" />}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      {open && (
        <div className="connect-session">
          {open === 'winbox-browser' && <RemoteWinBoxButton {...target} onClosed={close} />}
          {open === 'ssh' && (
            <ErrorBoundary fallback={<span role="alert">SSH unavailable. Reload to retry.</span>}>
              <Suspense fallback={<span role="status">Opening SSH…</span>}>
                <SSHTerminal {...target} deviceName={deviceName} onSessionClose={close} />
              </Suspense>
            </ErrorBoundary>
          )}
        </div>
      )}
    </div>
  )
}
