import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { DeviceLink } from '@/components/ui/device-link'
import { DeviceStatus } from '@/components/ui/device-status'
import { NativeSelect } from '@/components/ui/native-select'
import { toast } from '@/components/ui/toast'
import { signalColor } from '@/components/wireless/signal-color'
import { sectorsApi, wirelessApi, type DeviceResponse, type LinkResponse, type SectorResponse } from '@/lib/api'
import { canDelete, canWrite, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { counted } from '@/lib/utils'
import { SectorForm } from './SiteForms'
import { useSiteDevices } from './useSiteDevices'

/** The clients a set of access points carries, and how well they are heard on average. */
function clientWords(links: LinkResponse[]) {
  const heard = links.flatMap(l => l.signal_strength ?? [])
  return { count: links.length, average: heard.length ? Math.round(heard.reduce((a, b) => a + b, 0) / heard.length) : null }
}

export function SiteSectors({ tenantId, siteId }: { tenantId: string; siteId: string }) {
  const { user } = useAuth()
  const client = useQueryClient()
  const writable = canWrite(user)
  const [form, setForm] = useState<SectorResponse | 'new' | null>(null)
  const sectors = useQuery({ queryKey: ['sectors', tenantId, siteId], queryFn: () => sectorsApi.list(tenantId, siteId), retry: false })
  const devices = useSiteDevices(tenantId, siteId)
  const links = useQuery({
    queryKey: ['wireless-links', tenantId, siteId],
    queryFn: () => wirelessApi.getSiteLinks(tenantId, siteId),
    refetchInterval: 60000,
  })
  const refresh = () => {
    for (const key of ['site-devices', 'sectors']) void client.invalidateQueries({ queryKey: [key, tenantId, siteId] })
  }
  const assign = useMutation({
    mutationFn: ({ device, sector }: { device: string; sector: string | null }) => sectorsApi.assignDevice(tenantId, device, sector),
    onSettled: refresh,
  })
  const linksOf = useMemo(() => {
    const map = new Map<string, LinkResponse[]>()
    for (const l of links.data?.items ?? []) map.set(l.ap_device_id, [...(map.get(l.ap_device_id) ?? []), l])
    return map
  }, [links.data])

  const broken = [sectors, devices].find(q => q.isError && !q.data)
  if (broken) {
    return (
      <p role="alert" className="text-sm">
        {getErrorMessage(broken.error, 'The sectors did not load.')}{' '}
        <Button size="sm" variant="secondary" onClick={() => void broken.refetch()}>Try again</Button>
      </p>
    )
  }
  if (!sectors.data || !devices.data) return <p role="status" className="text-sm text-text-secondary">Loading sectors…</p>

  const known = sectors.data.items
  const rest = devices.data.filter(d => !known.some(s => s.id === d.sector_id))
  const remove = async (sector: SectorResponse) => {
    if (!await confirmAction('Delete this sector? Its devices stay on the site.', sector.name)) return
    try {
      await sectorsApi.delete(tenantId, siteId, sector.id)
      setForm(null)
      refresh()
    } catch (err) {
      toast({ title: 'The sector was not deleted', description: getErrorMessage(err), variant: 'destructive' })
    }
  }
  const section = (sector: SectorResponse | null, own: DeviceResponse[]) => {
    const { count, average } = clientWords(own.flatMap(d => linksOf.get(d.id) ?? []))
    const name = sector?.name ?? 'Not in a sector'
    return (
      <section key={sector?.id ?? 'none'} className="mt-6" aria-label={name}>
        <div className="mb-2 flex flex-wrap items-center gap-x-4">
          <h2 className="font-semibold">{name}</h2>
          <p className="text-text-secondary">
            {[sector?.azimuth != null && `${sector.azimuth}°`, count > 0 && counted(count, 'client', 'clients')].filter(Boolean).join(', ')}
            {average != null && <>, average <span className={signalColor(average)}>{average} dBm</span></>}
          </p>
          {sector && writable && <Button size="sm" variant="ghost" className="ml-auto" aria-label={'Edit ' + name} onClick={() => setForm(sector)}>Edit</Button>}
        </div>
        {sector?.description && <p className="mb-2 text-text-muted">{sector.description}</p>}
        {!own.length ? <p className="text-text-secondary">No devices in this sector.</p> : (
          <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
            {own.map(d => {
              const clients = linksOf.get(d.id) ?? []
              return (
                <li key={d.id} className="px-6 py-3">
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                    <span className="min-w-0 flex-1 basis-40 font-medium [overflow-wrap:anywhere]"><DeviceLink tenantId={tenantId} deviceId={d.id}>{d.hostname}</DeviceLink></span>
                    <DeviceStatus status={d.status} />
                    {writable && known.length > 0 && (
                      <NativeSelect aria-label={'Sector of ' + d.hostname} value={sector?.id ?? ''} disabled={assign.isPending}
                        onChange={e => assign.mutate({ device: d.id, sector: e.target.value || null })}>
                        <option value="">No sector</option>
                        {known.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
                      </NativeSelect>
                    )}
                  </div>
                  {clients.map(l => (
                    <div key={l.id} className="mt-1.5 flex gap-4 pl-4 text-text-secondary">
                      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]"><DeviceLink tenantId={tenantId} deviceId={l.cpe_device_id}>{l.cpe_hostname ?? l.client_mac}</DeviceLink></span>
                      {l.tx_ccq != null && <span>CCQ {l.tx_ccq}%</span>}
                      {l.signal_strength != null && <span className={signalColor(l.signal_strength)}>{l.signal_strength} dBm</span>}
                    </div>
                  ))}
                </li>
              )
            })}
          </ul>
        )}
      </section>
    )
  }

  return (
    <div className="text-sm">
      {writable && <Button onClick={() => setForm('new')}>New sector</Button>}
      {assign.isError && <p role="alert" className="mt-4 text-error">{getErrorMessage(assign.error, 'The device was not moved.')}</p>}
      {!known.length && <p className="mt-4 text-text-secondary">No sectors yet. A sector groups the access points that face one way.</p>}
      {known.map(s => section(s, devices.data.filter(d => d.sector_id === s.id)))}
      {rest.length > 0 && section(null, rest)}
      {form && (
        <SectorForm tenantId={tenantId} siteId={siteId} sector={form === 'new' ? undefined : form} onClose={() => setForm(null)}
          onDelete={form !== 'new' && canDelete(user) ? () => void remove(form) : undefined} />
      )}
    </div>
  )
}
