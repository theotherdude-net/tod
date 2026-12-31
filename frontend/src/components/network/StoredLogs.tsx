import { useEffect, useRef, useState } from 'react'
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { isAxiosError } from 'axios'
import { ChevronDown, ChevronRight, RefreshCw } from 'lucide-react'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { cn } from '@/lib/utils'
import { lossReason } from '@/lib/flows'
import { lossFor, telemetryApi, type Gap, type StoredEvent } from '@/lib/telemetryApi'
import { useVirtualRows } from '@/hooks/useVirtualRows'
import { Button } from '@/components/ui/button'
import { NativeSelect } from '@/components/ui/native-select'
import { LoadingText } from '@/components/ui/skeleton'

const SEVERITIES = ['emergency', 'alert', 'critical', 'error', 'warning', 'notice', 'info', 'debug']
const SOURCES: Record<string, string> = { syslog: 'Syslog', trap: 'SNMP traps' }
const RANGES = [
  [1, 'Last hour'],
  [24, 'Last 24 hours'],
  [168, 'Last 7 days'],
  [720, 'Last 30 days'],
  // The server allows 90 days by its own clock. An hour of slack absorbs a slow browser clock.
  [2159, 'Last 90 days'],
] as const
const PAGE = 100
const GAPS_SHOWN = 3
const control = 'min-h-8 rounded border border-border-default bg-panel px-2 text-xs text-text-primary'
const columns = 'xl:grid xl:grid-cols-[11.5rem_11.5rem_6.5rem_8rem_minmax(0,1fr)]'

// Log lines need seconds, which the shared date format leaves out.
const clock = new Intl.DateTimeFormat('en-US', {
  year: 'numeric', month: 'short', day: 'numeric',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})
const at = (iso: string) => clock.format(new Date(iso))

function drift(seconds: number | null) {
  const n = Math.abs(seconds ?? 0)
  if (n < 60) return null
  const [size, unit] = n >= 31536000 ? [31536000, 'y'] : n >= 86400 ? [86400, 'd'] : n >= 3600 ? [3600, 'h'] : [60, 'min']
  return `device clock ${Math.floor(n / size)} ${unit} ${seconds! > 0 ? 'ahead' : 'behind'}`
}

function explain(error: unknown) {
  const status = isAxiosError(error) ? error.response?.status : undefined
  if (status === 503) return 'The search took too long. Narrow the time range and try again.'
  if (status === 403) return 'You do not have access to stored events.'
  if (status === 422) return 'The server did not accept these filters. Change them and try again.'
  return 'Stored events are unavailable. Refresh to try again.'
}

/** Syslog and traps TOD has stored for one device. */
export function StoredLogs({
  tenantId,
  deviceId,
  active,
  gaps,
  onRefresh,
}: {
  tenantId: string
  deviceId: string
  active: boolean
  gaps: Gap[]
  onRefresh: () => void
}) {
  const { user } = useAuth()
  const client = useQueryClient()
  const [hours, setHours] = useState(24)
  const [source, setSource] = useState('')
  const [severity, setSeverity] = useState('')
  const [draft, setDraft] = useState('')
  const [text, setText] = useState('')
  // The server counts characters, not UTF-16 units.
  const length = [...draft].length
  useEffect(() => {
    const timer = setTimeout(() => setText([...draft].length < 2 ? '' : draft), 300)
    return () => clearTimeout(timer)
  }, [draft])

  const queryKey = ['telemetry-events', tenantId, deviceId, hours, source, severity, text]
  const events = useInfiniteQuery({
    queryKey,
    initialPageParam: undefined as { cursor: string; from: string } | undefined,
    queryFn: async ({ pageParam, signal }) => {
      // Older pages keep the start of the first one.
      const from = pageParam?.from ?? new Date(Date.now() - hours * 3600_000).toISOString()
      const page = await telemetryApi.events(
        tenantId,
        {
          from,
          device_id: deviceId,
          source: source || undefined,
          severity_max: severity ? Number(severity) : undefined,
          text: text || undefined,
          cursor: pageParam?.cursor,
          limit: PAGE,
        },
        signal,
      )
      return { ...page, from }
    },
    getNextPageParam: (last) => (last.next ? { cursor: last.next, from: last.from } : undefined),
    enabled: active,
    // A slow search must not repeat by itself. Nothing refetches a loaded list but Refresh.
    retry: false,
    staleTime: Infinity,
    gcTime: 0,
  })
  const first = events.data?.pages[0]
  const items = events.data?.pages.flatMap((p) => p.items) ?? []
  const last = events.data?.pages.at(-1)
  // The server stopped before it filled the page. Older events may still match.
  const partial = !!last?.next && last.items.length < PAGE
  const missing = first
    ? lossFor(gaps, deviceId).filter(
        (g) =>
          g.source in SOURCES &&
          (!source || g.source === source) &&
          Date.parse(g.from) <= Date.parse(first.as_of) &&
          (!g.to || Date.parse(g.to) >= Date.parse(first.from)),
      )
    : []

  return (
    <div className="mt-3 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          aria-label="Search messages"
          aria-describedby={length === 1 ? 'stored-search-hint' : undefined}
          placeholder="Search messages"
          maxLength={80}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          className={cn(control, 'min-w-[200px] flex-1 placeholder:text-text-muted')}
        />
        <NativeSelect aria-label="Time range" className={control} value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {RANGES.map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </NativeSelect>
        <NativeSelect aria-label="Source" className={control} value={source} onChange={(e) => setSource(e.target.value)}>
          <option value="">All sources</option>
          {Object.entries(SOURCES).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </NativeSelect>
        <NativeSelect aria-label="Minimum severity" className={control} value={severity} onChange={(e) => setSeverity(e.target.value)}>
          <option value="">Any severity</option>
          {SEVERITIES.map((word, n) => (
            <option key={word} value={n}>{n ? word + ' or worse' : word}</option>
          ))}
        </NativeSelect>
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            onRefresh()
            void client.resetQueries({ queryKey, exact: true })
          }}
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden /> Refresh
        </Button>
      </div>
      {length === 1 && (
        <p id="stored-search-hint" role="status" className="text-xs text-text-secondary">
          Enter at least 2 characters to search.
        </p>
      )}
      {severity && <p className="text-xs text-text-secondary">Events without a severity are hidden.</p>}

      {missing.length > 0 && (
        <div role="status" className="rounded-lg border border-border-default bg-panel p-3 text-xs">
          <p className="font-medium text-warning">Events may be missing.</p>
          <ul className="mt-1 text-text-secondary">
            {missing.slice(0, GAPS_SHOWN).map((g, n) => (
              <li key={n}>
                {SOURCES[g.source]}: {g.dropped == null ? 'unknown number of' : g.dropped.toLocaleString('en-US')}{' '}
                {g.dropped === 1 ? 'event' : 'events'} dropped, {at(g.from)}{' '}
                {g.to ? (g.to === g.from ? '' : 'to ' + at(g.to)) : 'onward'} ({lossReason(g.reason)})
                {g.scope === 'exporter' ? ' · from this device' : g.scope === 'organization' ? ' · for the whole organization' : ''}
              </li>
            ))}
          </ul>
          {missing.length > GAPS_SHOWN && (
            <p className="mt-1 text-text-secondary">{missing.length - GAPS_SHOWN} more in this time range.</p>
          )}
        </div>
      )}
      {hours > 24 && (
        <p className="text-xs text-text-secondary">Gaps that ended more than 24 hours ago are not shown.</p>
      )}

      {events.isError && <p role="alert" className="text-sm text-error">{explain(events.error)}</p>}
      {events.isLoading ? (
        <div className="py-8 text-center"><LoadingText /></div>
      ) : items.length > 0 ? (
        <EventList items={items} more={events.hasNextPage} />
      ) : last && !last.next ? (
        <p role="status" className="rounded-lg border border-border-default bg-panel p-8 text-center text-sm">
          No stored events match in this range.
        </p>
      ) : null}

      {partial && (
        <p role="status" className="text-xs text-text-secondary">
          Searched back to {at(last.searched_to)}. {items.length ? 'No more matches so far.' : 'No matches so far.'}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-3 text-xs text-text-secondary">
        {events.hasNextPage && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              if (!events.isFetchingNextPage) void events.fetchNextPage()
            }}
          >
            {events.isFetchingNextPage ? 'Loading…' : partial ? 'Search older' : 'Load older'}
          </Button>
        )}
        {first && items.length > 0 && (
          <span className="tabular-nums">
            {items.length.toLocaleString('en-US')} loaded · as of {at(first.as_of)}
          </span>
        )}
        {isSuperAdmin(user) && (
          <Link to="/integrations" className="ml-auto text-accent underline">Unmatched senders</Link>
        )}
      </div>
    </div>
  )
}

function EventList({ items, more }: { items: StoredEvent[]; more: boolean }) {
  const scroll = useRef<HTMLDivElement>(null)
  // Kept here because a row unmounts when it scrolls away.
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())
  const list = useVirtualRows({
    count: items.length,
    getScrollElement: () => scroll.current,
    estimateSize: () => 50,
    getItemKey: (n) => items[n].id,
    overscan: 10,
  })
  const toggle = (id: string) =>
    setOpen((before) => {
      const next = new Set(before)
      if (!next.delete(id)) next.add(id)
      return next
    })
  return (
    <div
      ref={scroll}
      role="region"
      aria-label="Stored events"
      tabIndex={0}
      className="max-h-[600px] overflow-y-auto rounded-lg border border-border-default bg-panel text-xs"
    >
      <div role="table" aria-label="Stored events" aria-rowcount={more ? -1 : items.length + 1}>
        <div role="rowgroup" className="z-10 border-b border-border-default bg-elevated max-xl:sr-only xl:sticky xl:top-0">
          <div role="row" aria-rowindex={1} className={columns}>
            {['Received', 'Device time', 'Severity', 'Program', 'Message'].map((name) => (
              <span key={name} role="columnheader" className="px-3 py-2 font-medium text-text-secondary">{name}</span>
            ))}
          </div>
        </div>
        <div role="rowgroup" className="relative" style={{ height: list.height }}>
          {list.rows.map((v) => (
            <div
              key={v.key}
              ref={list.measureElement}
              data-index={v.index}
              role="row"
              aria-rowindex={v.index + 2}
              className={cn(
                'absolute left-0 top-0 flex w-full flex-wrap gap-x-3 border-b border-border-subtle px-3 py-1.5 [overflow-wrap:anywhere] xl:gap-x-0 xl:px-0',
                columns,
              )}
              style={{ transform: `translateY(${v.start}px)` }}
            >
              <Cells event={items[v.index]} open={open.has(items[v.index].id)} toggle={toggle} />
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

function Cells({ event: e, open, toggle }: { event: StoredEvent; open: boolean; toggle: (id: string) => void }) {
  const off = drift(e.drift_seconds)
  const tone = e.severity == null || e.severity > 4 ? 'text-text-secondary' : e.severity === 4 ? 'text-warning' : 'text-error'
  const count = e.attributes.varbind_count ?? e.attributes.varbinds?.length ?? 0
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <>
      <div role="cell" className="tabular-nums text-text-secondary xl:px-3">{at(e.received_at)}</div>
      <div role="cell" className="tabular-nums text-text-secondary xl:px-3">
        <span aria-hidden className="xl:hidden">Device time: </span>
        <span>{e.device_time ? at(e.device_time) : e.device_time_text || 'not sent'}</span>
        {off && <span className="ml-1 rounded bg-warning/10 px-1 text-warning xl:ml-0 xl:block xl:w-fit">{off}</span>}
      </div>
      <div role="cell" className={cn('xl:px-3', tone)}>{e.severity == null ? '—' : SEVERITIES[e.severity]}</div>
      <div role="cell" className="text-text-secondary xl:px-3">{e.program || '—'}</div>
      <div role="cell" className="min-w-0 basis-full xl:px-3">
        <span className="whitespace-pre-wrap font-mono">{e.message}</span>
        {e.truncated && <span className="ml-2 rounded bg-elevated px-1 text-text-secondary">truncated</span>}
        {e.source === 'trap' && (
          <button type="button" aria-expanded={open} onClick={() => toggle(e.id)} className="ml-2 inline-flex items-center text-accent">
            <Chevron className="h-3.5 w-3.5" aria-hidden />
            Trap variables ({count})
          </button>
        )}
      </div>
      {/* The full row width: inside the Message column, OIDs and names broke mid-token. */}
      {e.source === 'trap' && open && (
        <div role="cell" className="basis-full xl:col-span-full xl:px-3">
          <Variables event={e} count={count} />
        </div>
      )}
    </>
  )
}

function Variables({ event, count }: { event: StoredEvent; count: number }) {
  const { trap_oid: oid, varbinds = [] } = event.attributes
  const names = event.oid_names ?? {}
  return (
    <div className="space-y-1 py-2">
      {oid && (
        <p>
          Trap OID <span className="font-mono">{oid}</span>
          {names[oid] && ' · ' + names[oid]}
        </p>
      )}
      {varbinds.length > 0 && (
        <table aria-label="Trap variables" className="w-full text-left">
          <thead className="text-text-secondary">
            <tr>
              {['OID', 'Name', 'Type', 'Value'].map((name) => (
                <th key={name} scope="col" className="whitespace-nowrap pr-3 font-medium">{name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {varbinds.map(([id, type, value], n) => (
              <tr key={n} className="border-t border-border-subtle align-top">
                <td className="min-w-[5rem] py-1 pr-3 font-mono">{id}</td>
                <td className="min-w-[5rem] py-1 pr-3">{names[id] ?? '—'}</td>
                <td className="whitespace-nowrap py-1 pr-3">{type}</td>
                <td className="min-w-[5rem] whitespace-pre-wrap py-1 font-mono">{value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {varbinds.length < count && (
        <p className="text-text-secondary">{varbinds.length} of {count} variables stored.</p>
      )}
    </div>
  )
}
