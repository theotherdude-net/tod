import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { DeviceLink } from '@/components/ui/device-link'
import { PageHeader } from '@/components/ui/page-header'
import { api, metricsApi } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { counted, formatDateTime } from '@/lib/utils'
import { signalColor } from './signal-color'
import { WirelessLinksTable } from './WirelessLinksTable'

/** The server lists at most this many weak radios. */
const MOST = 10

interface Counts {
  signal: number | null
  native: number | null
  sites: { label: string; wireless: number; wired: number; total: number; unavailable?: boolean; aps: { name: string; count: number }[] }[]
}

function summaryOf({ sites, native, signal }: Counts) {
  const read = sites.filter(s => !s.unavailable)
  const known = read.length === sites.length && (sites.length > 0 || native != null)
  return [
    known
      ? counted(sites.reduce((sum, s) => sum + s.wireless, native ?? 0), 'wireless client', 'wireless clients') + ' connected.'
      : sites.length ? 'Some client counts could not be read, so there is no total.' : 'No access point has reported yet.',
    signal != null && `The weakest average signal is ${signal} dBm.`,
  ].filter(Boolean).join(' ')
}

/** A null organization means all of them, which only a super admin can read. */
export function WirelessPage({ tenantId }: { tenantId: string | null }) {
  const counts = useQuery({
    queryKey: ['wireless-counts', tenantId],
    enabled: !!tenantId,
    refetchInterval: 30000,
    retry: false,
    queryFn: async () => (await api.get<Counts>('/api/tenants/' + tenantId + '/fleet/wireless-counts')).data,
  })
  const issues = useQuery({
    queryKey: ['wireless-issues', tenantId],
    queryFn: () => (tenantId ? metricsApi.wirelessIssues(tenantId) : metricsApi.fleetWirelessIssues()),
    refetchInterval: 30000,
    retry: false,
  })
  const sites = counts.data?.sites ?? []

  return (
    <>
      <PageHeader>Wireless</PageHeader>
      <p className="mt-2 text-text-secondary">
        {!tenantId
          ? 'Weak radios in every organization. Select an organization in the header for its clients and links.'
          : counts.data ? summaryOf(counts.data)
            : counts.isError ? getErrorMessage(counts.error, 'The client counts did not load.') : 'Counting clients…'}
      </p>

      <section className="mt-8 text-sm" aria-labelledby="weak">
        <h2 id="weak" className="mb-2 text-base font-semibold">Needs attention</h2>
        {issues.isError && (
          <p role="alert" className="mb-3">
            {getErrorMessage(issues.error, 'The weak radios did not load.')}{' '}
            {issues.data && `This list is from ${formatDateTime(issues.dataUpdatedAt)}. `}
            <Button size="sm" variant="secondary" onClick={() => void issues.refetch()}>Try again</Button>
          </p>
        )}
        {!issues.data ? !issues.isError && <p role="status" className="text-text-secondary">Checking radios…</p>
          : !issues.data.length ? (
            <p className="text-text-secondary">
              {tenantId && counts.data && counts.data.signal == null
                ? 'There are no signal readings, so TOD can’t tell how the radios are doing.'
                : 'No weak radios among those that reported in the last hour.'}
            </p>
          ) : (
            <>
              <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
                {issues.data.map(i => (
                  <li key={i.device_id + i.interface} className="flex flex-wrap items-center gap-x-5 gap-y-1 px-6 py-3">
                    <span className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
                      <span className="font-medium">
                        {tenantId
                          ? <DeviceLink tenantId={tenantId} deviceId={i.device_id}>{i.hostname}</DeviceLink>
                          : <Link to="/devices" search={{ device: i.device_id }} className="hover:underline">{i.hostname}</Link>}
                      </span>{' '}
                      <span className="text-text-secondary">{i.interface}{i.tenant_name && ', ' + i.tenant_name}</span>
                    </span>{' '}
                    {i.signal != null && <span className={signalColor(i.signal)}>{i.signal} dBm</span>}{' '}
                    {i.ccq != null && <span className="text-text-secondary">CCQ {i.ccq}%</span>}{' '}
                    <span className="text-text-secondary">{i.client_count ? counted(i.client_count, 'client', 'clients') : 'No clients, had some today'}</span>{' '}
                    {i.frequency > 0 && <span className="text-text-muted">{i.frequency} MHz</span>}
                  </li>
                ))}
              </ul>
              {issues.data.length >= MOST && <p className="mt-2 text-text-muted">These are the {MOST} worst. There may be more.</p>}
            </>
          )}
      </section>

      {tenantId && (
        <section className="mt-8" aria-labelledby="links">
          <h2 id="links" className="mb-2 font-semibold">Links</h2>
          <WirelessLinksTable tenantId={tenantId} />
        </section>
      )}

      {sites.length > 0 && (
        <section className="mt-8 text-sm" aria-labelledby="unifi">
          <h2 id="unifi" className="mb-2 text-base font-semibold">UniFi access points</h2>
          <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
            {sites.map((s, n) => (
              <li key={n} className="px-6 py-3">
                <div className="flex flex-wrap justify-between gap-x-4">
                  <span className="font-medium">{s.label}</span>{' '}
                  <span className="text-text-secondary">
                    {s.unavailable ? 'Client counts could not be read' : `${s.wireless} wireless, ${s.wired} wired`}
                    {!s.unavailable && s.total > s.wireless + s.wired && `, ${s.total - s.wireless - s.wired} other`}
                  </span>
                </div>
                {!s.unavailable && s.aps.map((ap, k) => (
                  <div key={k} className="mt-1.5 flex justify-between gap-4 pl-4 text-text-secondary">
                    <span className="min-w-0 [overflow-wrap:anywhere]">{ap.name}</span><span>{ap.count}</span>
                  </div>
                ))}
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}
