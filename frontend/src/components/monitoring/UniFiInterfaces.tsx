import { formatDateTime } from '@/lib/utils'
import { useQuery } from '@tanstack/react-query'
import { metricsApi } from '@/lib/api'

function speed(value?: number | null) {
  if (!value) return '—'
  return value >= 1000 ? value / 1000 + ' Gbps' : value + ' Mbps'
}

export function UniFiInterfaces({
  tenantId,
  deviceId,
  expanded = false,
  onSelectInterface,
}: {
  tenantId: string
  deviceId: string
  expanded?: boolean
  onSelectInterface?: (name: string) => void
}) {
  const { data, isError, dataUpdatedAt } = useQuery({
    queryKey: ['unifi-interfaces', tenantId, deviceId],
    queryFn: () => metricsApi.unifiInterfaces(tenantId, deviceId),
    refetchInterval: 60000,
    staleTime: 30000,
  })
  if (isError) return <p className="text-xs text-warning">Could not refresh UniFi interfaces.</p>
  if (!data) return <p className="text-xs text-text-muted">Waiting for UniFi interface details.</p>
  const { ports, radios, retries } = data
  const hybrid = ports.some((p) => p.snmp_name)
  const stale = dataUpdatedAt - Date.parse(data.observed_at) > 660000
  return (
    <details open={expanded} className="rounded-lg border border-border bg-panel p-3 text-sm">
      <summary className="cursor-pointer font-medium text-accent">
        Ports and radios{' '}
        <span className="ml-2 font-normal text-text-muted">
          {ports.length ? ports.length + ' ports · ' : ''}
          {radios.length} radios
        </span>
      </summary>
      <p className={stale ? 'mt-2 text-xs text-warning' : 'mt-2 text-xs text-text-muted'}>
        {stale ? 'Stale · ' : ''}Last reported {formatDateTime(data.observed_at)}
      </p>
      {ports.length > 0 && (
        <div className="mt-3 overflow-x-auto">
          <table aria-label="UniFi ports" className="w-full whitespace-nowrap text-left text-xs">
            <thead className="text-text-muted">
              <tr>
                {['Port', 'State', 'Link speed', 'Maximum', 'PoE'].map((h) => (
                  <th className="py-2 pr-4 font-medium" key={h}>
                    {h}
                  </th>
                ))}
                {hybrid && <th>SNMP traffic</th>}
              </tr>
            </thead>
            <tbody>
              {ports.map((p) => (
                <tr key={p.idx} className="border-t border-border">
                  <td className="py-2.5 pr-4 font-medium">
                    {p.idx} · {p.connector === 'SFPPLUS' ? 'SFP+' : (p.connector ?? '—')}
                  </td>
                  <td className={p.state === 'UP' ? 'pr-4 text-success' : 'pr-4 text-text-muted'}>
                    {p.state === 'UP' ? 'Up' : p.state === 'DOWN' ? 'Down' : (p.state ?? '—')}
                  </td>
                  <td className="pr-4">{p.state === 'UP' ? speed(p.speedMbps) : '—'}</td>
                  <td className="pr-4">{speed(p.maxSpeedMbps)}</td>
                  <td>
                    {p.poe
                      ? [p.poe.standard, p.poe.enabled === false ? 'Off' : p.poe.state]
                          .filter(Boolean)
                          .join(' · ') || '—'
                      : '—'}
                  </td>
                  {hybrid && (
                    <td>
                      {p.snmp_name && onSelectInterface ? (
                        <button
                          type="button"
                          className="text-accent underline"
                          onClick={() => onSelectInterface(p.snmp_name!)}
                        >
                          Graph {p.snmp_name}
                        </button>
                      ) : (
                        (p.snmp_name ?? '—')
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-xs text-text-muted">
            Link speed is the negotiated rate.{' '}
            {hybrid
              ? 'Port RX and TX come from SNMP. UniFi supplies the uplink graph.'
              : 'UniFi reports traffic for the uplink only.'}
          </p>
        </div>
      )}
      {radios.length > 0 && (
        <div className="mt-3 grid gap-2 grid-cols-[repeat(auto-fit,minmax(min(100%,15rem),1fr))]">
          {radios.map((r, i) => {
            const retry = retries.filter((x) => x.frequencyGHz === r.frequencyGHz)
            const pct =
              retry.length === 1 &&
              radios.filter((x) => x.frequencyGHz === r.frequencyGHz).length === 1
                ? retry[0].txRetriesPct
                : null
            return (
              <div key={i} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded border border-border px-3 py-2">
                <div className="font-medium">
                  {r.frequencyGHz} GHz{' '}
                  <span className="ml-1 text-xs text-text-muted">{r.wlanStandard}</span>
                </div>
                <div className="text-xs text-text-secondary">
                  Channel {r.channel ?? '—'} ·{' '}
                  {r.channelWidthMHz != null ? r.channelWidthMHz + ' MHz' : '—'}
                </div>
                <div className="text-xs text-text-muted">
                  TX retries {pct == null ? '—' : pct.toFixed(1) + '%'}
                </div>
              </div>
            )
          })}
        </div>
      )}
      {!ports.length && !radios.length && <p>No port or radio details reported.</p>}
    </details>
  )
}
