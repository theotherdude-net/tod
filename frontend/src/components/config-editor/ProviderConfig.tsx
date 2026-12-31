import { useQuery } from '@tanstack/react-query'
import { api, type InventoryDevice } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { getErrorMessage } from '@/lib/errors'

import { SiteEditor } from './SiteEditor'
type Config = {
  provider: string
  site: string
  writable: boolean
  interfaces: {
    ports: {
      idx: number
      connector?: string
      state?: string
      speedMbps?: number
    }[]
    radios: {
      frequencyGHz: number
      channel?: number
      channelWidthMHz?: number
    }[]
  } | null
}
const timeout = 90000
export function ProviderConfig({
  device,
  tenant,
  back,
}: {
  device: InventoryDevice
  tenant: string
  back: () => void
}) {
  const url = '/api/tenants/' + tenant + '/integrations/configuration/' + device.id
  const { data, isPending, error, refetch } = useQuery({
    queryKey: ['provider-config', url],
    queryFn: async () => (await api.get<Config>(url, { timeout })).data,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const status = (error as { response?: { status: number } } | null)?.response?.status
  return (
    <>
      <PageHeader>Configuration · {device.hostname}</PageHeader>
      <Button className="mt-5" variant="secondary" onClick={back}>Change device</Button>
      <div className="mt-6 space-y-5 text-sm">
        {isPending ? (
          <p>Loading available settings…</p>
        ) : !data ? (
          <div role="status">
            {status === 404
              ? 'Monitoring only. No configuration provider is linked to this device.'
              : status === 403
                ? 'An organization administrator is required for provider settings.'
                : <>
                    {getErrorMessage(error, 'Unable to load settings. Check the connected service and retry.')}{' '}
                    <Button size="sm" variant="secondary" onClick={() => void refetch()}>Try again</Button>
                  </>}
          </div>
        ) : (
          <>
            <h2 className="text-base font-semibold">{data.provider} · Device settings</h2>
            <p className="text-text-secondary">
              UniFi reports ports and radios as read-only. Edit them in UniFi Network.
            </p>
            {!!(data.interfaces?.radios.length || data.interfaces?.ports.length) && (
              <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel [&>li]:px-6 [&>li]:py-2.5">
                {data.interfaces.radios.map((r, i) => (
                  <li key={i}>{r.frequencyGHz} GHz radio, channel {r.channel ?? 'not known'}{r.channelWidthMHz ? `, ${r.channelWidthMHz} MHz wide` : ''}</li>
                ))}
                {data.interfaces.ports.map((p) => (
                  <li key={p.idx}>Port {p.idx}, {[p.connector, p.state, p.speedMbps && p.speedMbps + ' Mbps'].filter(Boolean).join(', ')}</li>
                ))}
              </ul>
            )}
            <div className="pt-3">
              <h2 className="text-base font-semibold">Site settings · {data.site}</h2>
              <p className="text-text-secondary">
                Changes apply across this site. Your UniFi key must allow writes. There is no
                automatic rollback.
              </p>
            </div>
            <SiteEditor base={url + '/settings'} site={data.site} writable={data.writable} />
          </>
        )}
      </div>
    </>
  )
}
