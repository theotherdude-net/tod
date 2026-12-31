import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { NativeSelect } from '@/components/ui/native-select'
import { toast } from '@/components/ui/toast'
import { sectorsApi, sitesApi, type DeviceResponse } from '@/lib/api'
import { canWrite, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'

/** Where a device is: its site and, on a site that has sectors, its sector. */
export function DevicePlace({ tenantId, device, row }: {
  tenantId: string
  device: Pick<DeviceResponse, 'id' | 'site_id' | 'site_name' | 'sector_id' | 'sector_name'>
  /** Draws one line of the page around it. */
  row: (label: string, value: ReactNode) => ReactNode
}) {
  const { user } = useAuth()
  const client = useQueryClient()
  const writable = canWrite(user)
  const site = device.site_id
  const sites = useQuery({ queryKey: ['sites', tenantId], queryFn: () => sitesApi.list(tenantId), enabled: writable })
  const sectors = useQuery({
    queryKey: ['sectors', tenantId, site],
    queryFn: () => sectorsApi.list(tenantId, site!),
    enabled: writable && !!site,
  })
  const move = useMutation({
    mutationFn: async (to: { site: string } | { sector: string }) => {
      if ('sector' in to) await sectorsApi.assignDevice(tenantId, device.id, to.sector || null)
      else if (to.site) await sitesApi.assignDevice(tenantId, to.site, device.id)
      else if (site) await sitesApi.removeDevice(tenantId, site, device.id)
    },
    onSettled: () => {
      for (const key of ['device', 'devices', 'sites', 'site-devices', 'sectors']) void client.invalidateQueries({ queryKey: [key] })
    },
    onError: (error) => toast({ title: 'The device was not moved', description: getErrorMessage(error), variant: 'destructive' }),
  })
  if (!writable) {
    return <>{row('Site', device.site_name ?? 'No site')}{device.sector_name && row('Sector', device.sector_name)}</>
  }
  const choices = sectors.data?.items ?? []
  return (
    <>
      {row('Site', (
        <NativeSelect aria-label="Site" className="max-w-full" value={site ?? ''} disabled={move.isPending}
          onChange={(e) => move.mutate({ site: e.target.value })}>
          <option value="">No site</option>
          {site && !sites.data?.sites.some((s) => s.id === site) && <option value={site}>{device.site_name ?? 'This site'}</option>}
          {sites.data?.sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </NativeSelect>
      ))}
      {choices.length > 0 && row('Sector', (
        <NativeSelect aria-label="Sector" className="max-w-full" value={device.sector_id ?? ''} disabled={move.isPending}
          onChange={(e) => move.mutate({ sector: e.target.value })}>
          <option value="">No sector</option>
          {choices.map((s) => <option key={s.id} value={s.id}>{s.name}{s.azimuth != null && `, ${s.azimuth}°`}</option>)}
        </NativeSelect>
      ))}
    </>
  )
}
