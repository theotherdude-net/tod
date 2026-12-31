import { useQuery } from '@tanstack/react-query'
import { AlertTriangle } from 'lucide-react'
import { FINDINGS, linkHealthApi, type Finding, type LinkRow } from '@/lib/linkHealthApi'
import { formatDateTime } from '@/lib/utils'

const NAME: Record<Finding, string> = { flapping: 'Flapping', errors_rising: 'Errors rising', speed_drop: 'Speed drop' }
const UNKNOWN = <span className="text-text-secondary">not known</span>
const count = (n: number) => n.toLocaleString('en-US')
const some = (n: number, one: string, many: string) => count(n) + ' ' + (n === 1 ? one : many)
// A reading the device did not state is not zero.
const known = (n: number | null) => (n == null ? UNKNOWN : count(n))
const speed = (n: number) => count(n) + ' Mb/s'

/** One finding in words, from the number the server measured. No cause is given. */
function words(kind: Finding, row: LinkRow) {
  const n = row.measures[kind] ?? 0
  if (kind === 'flapping') return 'Flapping: ' + some(n, 'link-down', 'link-downs')
  if (kind === 'errors_rising') return 'Errors rising: ' + some(n, 'interval', 'intervals') + ' in a row'
  return 'Speed drop: ' + n + '% below the 24-hour median'
}

/** Link health of one device's interfaces over the server's window. The server decides what is a finding. */
export function LinkHealth({
  tenantId,
  deviceId,
  active = true,
  names = [],
}: {
  tenantId: string
  deviceId: string
  active?: boolean
  /** Interfaces the device is known to have. One missing from the answer had no readings. */
  names?: string[]
}) {
  const health = useQuery({
    queryKey: ['link-health', tenantId, deviceId],
    queryFn: () => linkHealthApi.get(tenantId, deviceId),
    enabled: active,
    refetchInterval: 60000,
  })
  const data = health.data
  const items = data?.items ?? []
  const minutes = data?.window_minutes ?? 15
  // When the server examined less than the window, every number is for the shorter span.
  const cut = !!data?.cut?.length && !!data.examined_from
  const covered = cut ? Math.max(1, Math.round((Date.parse(data.as_of) - Date.parse(data.examined_from!)) / 60000)) : minutes
  const span = covered === 1 ? 'minute' : covered + ' minutes'
  const quiet = names.filter((n) => n !== 'UniFi uplink' && !items.some((i) => i.interface === n))
  const found = items.filter((i) => i.findings.length)
  // No measure and no finding: nothing could be worked out, which is not the same as no findings.
  const blank = items.filter((i) => !i.findings.length && !Object.keys(i.measures).length).length
  const cell = 'px-3 py-1.5'
  const shortened = cut && (
    <p role="status">
      This device has more readings than TOD examines at once. What is shown covers the last {span}, not {minutes}, and some
      interfaces may be missing.
    </p>
  )
  return (
    <section aria-labelledby="link-health" className="space-y-2 rounded-lg border border-border-default bg-panel p-4 text-sm">
      <h3 id="link-health" className="font-semibold">Link health</h3>
      {health.isError && (
        <p role="alert" className="flex flex-wrap items-center gap-3">
          <span>
            {data
              ? 'Could not refresh. Showing what TOD reported at ' + formatDateTime(health.dataUpdatedAt) + '.'
              : 'Link health could not be read.'}
          </span>
          <button className="text-accent underline" onClick={() => void health.refetch()}>Retry</button>
        </p>
      )}
      {health.isLoading ? (
        <p role="status">Loading link health…</p>
      ) : data && !items.length ? (
        <>
          {shortened}
          <p>No link health readings from this device in the last {span}.</p>
        </>
      ) : data ? (
        <>
          {shortened}
          <p>
            {found.length
              ? found.length + ' of ' + some(items.length, 'interface has', 'interfaces have') + ' findings: ' +
                found.map((i) => i.interface + ' ' + i.findings.map((f) => NAME[f].toLowerCase()).join(', ')).join('; ') + '.'
              : blank === items.length
                ? 'Nothing is known for ' + some(blank, 'interface', 'interfaces') + '.'
                : 'No findings on ' + some(items.length - blank, 'interface', 'interfaces') + '.'}
            {blank > 0 && blank < items.length && ' Nothing is known for ' + some(blank, 'other', 'others') + '.'}
            {quiet.length > 0 && ' ' + some(quiet.length, 'interface', 'interfaces') + ' had no readings.'}
          </p>
          <div className="overflow-x-auto">
            <table aria-label={'Link health, last ' + span} className="w-full">
              <thead>
                <tr>
                  {['Interface', 'Link', 'Speed', 'Errors', 'FCS errors', 'Drops', 'Link-downs', 'Findings'].map((name) => (
                    <th key={name} scope="col" className={cell + ' text-left text-xs font-medium text-text-secondary'}>{name}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {items.map((i) => {
                  const missing = FINDINGS.filter((f) => i.measures[f] == null).map((f) => NAME[f] + ' not known')
                  const none = i.findings.length || missing.length === FINDINGS.length ? [] : ['None']
                  return (
                    <tr key={i.interface} className="border-t border-border-subtle align-top">
                      <th scope="row" className={cell + ' text-left font-medium [overflow-wrap:anywhere]'}>{i.interface}</th>
                      <td className={cell}>{i.oper_up == null ? 'Unknown' : i.oper_up ? 'Up' : 'Down'}</td>
                      <td className={cell}>
                        {i.speed_mbps == null
                          ? UNKNOWN
                          : speed(i.speed_mbps) +
                            (i.findings.includes('speed_drop') && i.median_speed_mbps != null ? ' · median ' + speed(i.median_speed_mbps) : '')}
                      </td>
                      <td className={cell}>{known(i.errors)}</td>
                      <td className={cell}>{known(i.fcs_errors)}</td>
                      <td className={cell}>{known(i.drops)}</td>
                      <td className={cell}>{known(i.link_downs)}</td>
                      <td className={cell}>
                        {i.findings.length > 0 && (
                          <span className="font-medium text-warning">
                            <AlertTriangle aria-hidden className="mr-1 inline h-3.5 w-3.5" />
                            {i.findings.map((f) => words(f, i)).join(' · ')}
                          </span>
                        )}
                        {i.findings.length > 0 && missing.length > 0 && ' · '}
                        {[...none, ...missing].join(' · ')}
                      </td>
                    </tr>
                  )
                })}
                {quiet.map((name) => (
                  <tr key={name} className="border-t border-border-subtle">
                    <th scope="row" className={cell + ' text-left font-medium [overflow-wrap:anywhere]'}>{name}</th>
                    <td colSpan={7} className={cell + ' text-text-secondary'}>No link readings in the last {span}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.unnamed_link_downs > 0 && (
            <p>{some(data.unnamed_link_downs, 'link-down', 'link-downs')} could not be tied to an interface.</p>
          )}
          <p className="text-xs text-text-secondary">
            A finding is {data.limits.flapping} or more link-downs, errors rising in {data.limits.errors_rising} or more intervals
            in a row, or a speed {data.limits.speed_drop}% or more below the median of the previous 24 hours.
          </p>
          <p className="text-xs text-text-secondary">Link health is kept for 14 days.</p>
          <p className="text-xs text-text-secondary">As of {formatDateTime(data.as_of)}</p>
        </>
      ) : null}
    </section>
  )
}
