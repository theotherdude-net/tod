import { lazy, Suspense, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { DeviceLink } from '@/components/ui/device-link'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'
import { wirelessApi, type LinkResponse } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { cn, formatDateTime, groupsOf } from '@/lib/utils'
import { signalColor } from './signal-color'

// The chart library loads with the first history opened, not with the list.
const SignalHistoryChart = lazy(async () => ({ default: (await import('./SignalHistoryChart')).SignalHistoryChart }))

const SHOWN = 100
const STATES: Record<string, [words: string, color: string]> = {
  down: ['Down', 'text-error'],
  degraded: ['Weak', 'text-warning'],
  active: ['Up', 'text-success'],
  discovered: ['New', 'text-info'],
  stale: ['Not seen lately', 'text-text-muted'],
}
const cpeName = (link: LinkResponse) => link.cpe_hostname ?? link.client_mac

function LinkRow({ link, tenantId }: { link: LinkResponse; tenantId: string }) {
  const [open, setOpen] = useState(false)
  const [words, color] = STATES[link.state] ?? [link.state, 'text-text-muted']
  const quiet = link.state === 'down' || link.state === 'stale'
  return (
    <li>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 py-2 pl-4 pr-6">
        <button type="button" aria-expanded={open} aria-label={'Signal history of ' + cpeName(link)} onClick={() => setOpen(!open)}
          className="rounded-full p-2 text-text-muted hover:bg-elevated hover:text-text-primary">
          <ChevronRight aria-hidden className={cn('size-4', open && 'rotate-90')} />
        </button>
        <span className="-ml-3 min-w-0 flex-1 basis-40 font-medium [overflow-wrap:anywhere]">
          <DeviceLink tenantId={tenantId} deviceId={link.cpe_device_id}>{cpeName(link)}</DeviceLink>
        </span>
        <span className="flex flex-wrap items-center gap-x-5 max-sm:basis-full max-sm:pl-8">
          {link.signal_strength != null && <span className={signalColor(link.signal_strength)}>{link.signal_strength} dBm</span>}
          {link.tx_ccq != null && <span className="text-text-secondary">CCQ {link.tx_ccq}%</span>}
          {(link.tx_rate || link.rx_rate) && (
            <span className="text-text-muted max-sm:hidden">TX {link.tx_rate ?? 'unknown'}, RX {link.rx_rate ?? 'unknown'}</span>
          )}
          <span className={color} title={'Last seen ' + formatDateTime(link.last_seen)}>
            {words}{quiet && <span className="text-text-muted">, last seen {formatDateTime(link.last_seen)}</span>}
          </span>
        </span>
      </div>
      {open && (
        <div className="px-6 pb-4">
          <Suspense fallback={<p role="status" className="text-text-secondary">Loading the chart…</p>}>
            <SignalHistoryChart tenantId={tenantId} deviceId={link.ap_device_id} macAddress={link.client_mac} />
          </Suspense>
        </div>
      )}
    </li>
  )
}

/** The links of an organization, or of one site, under the access point that carries them. */
export function WirelessLinksTable({ tenantId, siteId }: { tenantId: string; siteId?: string }) {
  const [state, setState] = useState('')
  const [term, setTerm] = useState('')
  const [all, setAll] = useState(false)
  const links = useQuery({
    queryKey: ['wireless-links', tenantId, siteId],
    queryFn: () => (siteId ? wirelessApi.getSiteLinks(tenantId, siteId) : wirelessApi.getLinks(tenantId)),
    refetchInterval: 60000,
    retry: false,
  })
  const items = useMemo(() => links.data?.items ?? [], [links.data])
  const found = useMemo(() => {
    const find = term.trim().toLowerCase()
    return items.filter(l => (!state || l.state === state) &&
      `${cpeName(l)} ${l.ap_hostname ?? ''} ${l.client_mac}`.toLowerCase().includes(find))
  }, [items, state, term])

  if (!links.data) {
    return links.isError ? (
      <p role="alert" className="text-sm">
        {getErrorMessage(links.error, 'The wireless links did not load.')}{' '}
        <Button size="sm" variant="secondary" onClick={() => void links.refetch()}>Try again</Button>
      </p>
    ) : <p role="status" className="text-sm text-text-secondary">Loading links…</p>
  }
  if (!items.length) {
    return <p className="text-sm text-text-secondary">No wireless links found. TOD lists a link when both ends are devices it monitors.</p>
  }
  const present = Object.keys(STATES).filter(s => items.some(l => l.state === s))
  const shown = all ? found : found.slice(0, SHOWN)
  return (
    <div className="text-sm">
      <div className="mb-3 flex flex-wrap gap-2">
        <Input type="search" aria-label="Find a link" placeholder="Client or access point" className="w-56" value={term} onChange={e => setTerm(e.target.value)} />
        <NativeSelect aria-label="State" value={state} onChange={e => setState(e.target.value)}>
          <option value="">All {items.length}</option>
          {present.map(s => <option key={s} value={s}>{STATES[s][0]}, {items.filter(l => l.state === s).length}</option>)}
        </NativeSelect>
      </div>
      {!found.length ? <p className="text-text-secondary">No link matches.</p> : (
        <div className="overflow-hidden rounded-lg border border-border bg-panel">
          {groupsOf(shown, l => l.ap_device_id).map(([first, ...rest]) => (
            <section key={first.ap_device_id} className="border-b border-border-subtle last:border-0" aria-label={first.ap_hostname ?? 'Access point'}>
              <h3 className="px-6 pb-1 pt-4 font-semibold">
                <DeviceLink tenantId={tenantId} deviceId={first.ap_device_id}>{first.ap_hostname ?? 'Unnamed access point'}</DeviceLink>
              </h3>
              <ul className="divide-y divide-border-subtle">
                {[first, ...rest].map(l => <LinkRow key={l.id} link={l} tenantId={tenantId} />)}
              </ul>
            </section>
          ))}
        </div>
      )}
      {shown.length < found.length && (
        <Button variant="ghost" size="sm" className="mt-2" onClick={() => setAll(true)}>Show all {found.length}</Button>
      )}
    </div>
  )
}
