import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { NativeSelect } from '@/components/ui/native-select'
import { Button } from '@/components/ui/button'
import { formatDateTime } from '@/lib/utils'
import { coverageLines, flowsApi, flowWindow, formatBytes, groupLabel, lossReason, type By } from '@/lib/flows'
import { lossFor, type Gap } from '@/lib/telemetryApi'

const TABS: [By, string, string][] = [
  ['source', 'Sources', 'Source'],
  ['destination', 'Destinations', 'Destination'],
  ['conversation', 'Conversations', 'Conversation'],
  ['application', 'Applications', 'Application'],
]
// The server allows a week, and a day for conversations.
const RANGES = [
  [1, 'Last hour'],
  [6, 'Last 6 hours'],
  [24, 'Last 24 hours'],
  [168, 'Last 7 days'],
] as const
// Rows asked for. A full list may have been cut, and the screen says so.
const LIMIT = 25
const EXPORTERS = 100

function explain(error: unknown) {
  const status = isAxiosError(error) ? error.response?.status : undefined
  if (status === 503) return 'That took too long. Choose a shorter time range.'
  if (status === 403) return 'You do not have access to flows.'
  return 'Flows are unavailable. Try again.'
}

/** Top talkers for one exporter at a time. Exporters are listed apart and never added together. */
export function FlowsView({
  tenant,
  devices,
  gaps = [],
  focus,
  hours: opened = 1,
}: {
  tenant: string
  devices: { id: string; hostname: string }[]
  /** Loss TOD counted for this organization. Gaps are not kept per device. */
  gaps?: Gap[]
  /** One interface of one device, by the name its counters are kept under. */
  focus?: { device: string; name: string }
  hours?: number
}) {
  const [hours, setHours] = useState(opened)
  const [by, setBy] = useState<By>('source')
  const [chosen, choose] = useState('')
  // Removing the interface filter keeps the device and the range.
  const [all, setAll] = useState(false)
  const one = all ? undefined : focus
  const heading = useRef<HTMLHeadingElement>(null)
  const range = useRef<HTMLSelectElement>(null)
  // The control that opened this view is gone, so say where the operator is now.
  useEffect(() => heading.current?.focus(), [])
  const exporters = useQuery({
    queryKey: ['flow-exporters', tenant, hours],
    queryFn: ({ signal }) => flowsApi.top(tenant, { ...flowWindow(hours), limit: EXPORTERS }, signal),
    refetchInterval: 60000,
    enabled: !one,
  })
  const list = one ? [] : (exporters.data?.items ?? [])
  const device =
    one?.device ?? (list.some((e) => e.device_id === chosen) ? chosen : (list[0]?.device_id ?? ''))
  const top = useQuery({
    queryKey: ['flow-top', tenant, device, by, hours, one?.name],
    queryFn: ({ signal }) =>
      flowsApi.top(
        tenant,
        { ...flowWindow(hours), device_id: device, by, interface_name: one?.name, limit: LIMIT },
        signal,
      ),
    enabled: !!device,
    refetchInterval: 60000,
  })
  const name = (id?: string) => devices.find((d) => d.id === id)?.hostname ?? id ?? ''
  const [, plural, column] = TABS.find((t) => t[0] === by)!
  const items = top.data?.items ?? []
  const total = top.data?.coverage?.total_bytes ?? 0
  const estimated = items.some((i) => i.bytes_estimated != null)
  const failed = exporters.error ?? top.error
  const cover = top.data?.coverage
  // The window as the last answer saw it.
  const start = top.dataUpdatedAt - hours * 3600000
  const lost = lossFor(gaps, device).filter((g) => g.source === 'flow' && (!g.to || Date.parse(g.to) >= start))
  return (
    <section className="space-y-4 rounded-lg border border-border bg-panel p-6">
      {one && (
        <div className="flex flex-wrap items-center gap-3">
          <h2 ref={heading} tabIndex={-1} className="font-semibold">
            {one.name} on {name(one.device)}
          </h2>
          <button
            className="text-sm text-accent hover:underline"
            onClick={() => {
              choose(one.device)
              setAll(true)
              range.current?.focus()
            }}
          >
            Show all interfaces
          </button>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-3">
        {list.length > 0 && (
          <NativeSelect aria-label="Exporter" value={device} onChange={(e) => choose(e.target.value)}>
            {list.map((e) => (
              <option key={e.device_id} value={e.device_id}>
                {name(e.device_id)} · {e.bytes_estimated == null ? formatBytes(e.bytes) + ' as sent' : formatBytes(e.bytes_estimated) + ' estimated'}
              </option>
            ))}
          </NativeSelect>
        )}
        <NativeSelect
          ref={range}
          aria-label="Flow time range"
         
          value={hours}
          onChange={(e) => setHours(Number(e.target.value))}
        >
          {RANGES.filter(([h]) => by !== 'conversation' || h <= 24).map(([h, label]) => (
            <option key={h} value={h}>
              {label}
            </option>
          ))}
        </NativeSelect>
        <div role="group" aria-label="Group flows by" className="place-tabs !mb-0">
          {TABS.map(([id, label]) => (
            <button
              key={id}
              aria-pressed={by === id}
              onClick={() => {
                setBy(id)
                if (id === 'conversation' && hours > 24) setHours(24)
              }}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {list.length >= EXPORTERS && (
        <p className="text-sm text-text-secondary">
          The {EXPORTERS} largest exporters are listed. There may be more.
        </p>
      )}
      {failed ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm">
          <span>{explain(failed)}</span>
          <Button size="sm" variant="secondary"
            onClick={() => {
              if (!one) void exporters.refetch()
              if (device) void top.refetch()
            }}
          >
            Retry
          </Button>
        </div>
      ) : exporters.isLoading || (device && top.isLoading) ? (
        <p role="status" className="text-sm">
          Loading flows…
        </p>
      ) : !device ? (
        <p className="text-sm text-text-secondary">
          No device has sent flows in this window. Assign a flow sender under Connected services, then point the router at
          TOD.
        </p>
      ) : (
        <>
          {one && cover && !cover.interface && (
            <p className="text-sm text-warning">
              Not filtered to {one.name}: these are all flows from this device.{' '}
              {cover.compared_with_interface_counter.reason}
            </p>
          )}
          <ul className="space-y-0.5 text-sm text-text-secondary">
            {coverageLines(top.data?.coverage ?? null).map((line) => (
              <li key={line.text} className={line.warn ? 'text-warning' : undefined}>
                {line.text}
              </li>
            ))}
            {items.some((i) => i.time_estimated) && (
              <li>Some flows did not say when they happened; TOD used the time they arrived.</li>
            )}
          </ul>
          {lost.length > 0 && (
            <div role="status" className="rounded-inset bg-elevated/60 p-3 text-sm">
              <p className="font-medium text-warning">
                TOD discarded flow detail in this window.
              </p>
              <ul className="mt-1 text-text-secondary">
                {lost.slice(0, 5).map((g, n) => (
                  <li key={n}>
                    {g.dropped == null ? 'An unknown number' : g.dropped.toLocaleString('en-US')} dropped,{' '}
                    {formatDateTime(g.from)} {g.to ? (g.to === g.from ? '' : 'to ' + formatDateTime(g.to)) : 'onward'} (
                    {lossReason(g.reason)})
                    {g.scope === 'exporter' ? ' · from this exporter' : g.scope === 'organization' ? ' · for the whole organization' : ''}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {items.length > 0 && (
            <table aria-label={'Top ' + plural.toLowerCase()} className="w-full text-sm">
              <thead>
                <tr className="text-left text-text-muted">
                  <th scope="col" className="py-1 font-normal">
                    {column}
                  </th>
                  <th scope="col" className="py-1 text-right font-normal">
                    Bytes
                  </th>
                  {estimated && (
                    <th scope="col" className="py-1 text-right font-normal">
                      Estimated
                    </th>
                  )}
                  <th scope="col" className="w-1/4 py-1 pl-4 font-normal">
                    Share
                  </th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {items.map((i) => {
                  const label = groupLabel(by, i)
                  const share = total ? (i.bytes / total) * 100 : 0
                  return (
                    <tr key={label} className="border-t border-border-subtle">
                      <td className="break-all py-1.5 font-mono text-xs">
                        {label}
                        {i.time_estimated && <span className="ml-2 font-sans text-text-muted">time estimated</span>}
                      </td>
                      <td className="py-1.5 text-right">{formatBytes(i.bytes)}</td>
                      {estimated && (
                        <td className="py-1.5 text-right">{i.bytes_estimated == null ? '—' : formatBytes(i.bytes_estimated)}</td>
                      )}
                      <td className="py-1.5 pl-4">
                        <span className="flex items-center gap-2">
                          <span aria-hidden className="h-2 rounded-sm bg-accent" style={{ width: share + '%' }} />
                          {/* A row with bytes never reads as no share. */}
                          {share > 0 && share < 0.5 ? '<1%' : Math.round(share) + '%'}
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
          {items.length >= LIMIT && (
            <p className="text-sm text-text-secondary">The {LIMIT} largest. There may be more.</p>
          )}
          {cover?.first && cover.last && (
            <p className="text-right text-sm text-text-muted">
              Flows stored from {formatDateTime(cover.first)} to {formatDateTime(cover.last)}.
            </p>
          )}
        </>
      )}
    </section>
  )
}
