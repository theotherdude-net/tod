import { useState } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AxiosError } from 'axios'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { DeviceLink } from '@/components/ui/device-link'
import { DeviceStatus } from '@/components/ui/device-status'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { WirelessLinksTable } from '@/components/wireless/WirelessLinksTable'
import { metricsApi, sitesApi } from '@/lib/api'
import { canDelete, canWrite, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { cn, counted, formatUptime } from '@/lib/utils'
import { SiteAlerts } from './SiteAlerts'
import { SiteForm } from './SiteForms'
import { SiteSectors } from './SiteSectors'
import { useSiteDevices } from './useSiteDevices'
import { onlineColor, onlineWords } from './siteWords'

const TABS = ['Devices', 'Sectors', 'Links', 'Alerts'] as const

const loadColor = (pct: number) => (pct >= 90 ? 'text-error' : pct >= 70 ? 'text-warning' : 'text-text-secondary')

function Devices({ tenantId, siteId }: { tenantId: string; siteId: string }) {
  const devices = useSiteDevices(tenantId, siteId)
  const load = useQuery({
    queryKey: ['fleet-summary', tenantId],
    queryFn: () => metricsApi.fleetSummary(tenantId),
    refetchInterval: 60000,
  })
  if (!devices.data) {
    return devices.isError ? (
      <p role="alert" className="text-sm">
        {getErrorMessage(devices.error, 'The devices did not load.')}{' '}
        <Button size="sm" variant="secondary" onClick={() => void devices.refetch()}>Try again</Button>
      </p>
    ) : <p role="status" className="text-sm text-text-secondary">Loading devices…</p>
  }
  if (!devices.data.length) {
    return (
      <p className="text-sm text-text-secondary">
        No devices here yet. Select some in <Link to="/devices" className="text-accent hover:underline">Devices</Link> and assign them to this site.
      </p>
    )
  }
  const now = new Map(load.data?.map(d => [d.id, d]))
  const rows = [...devices.data].sort((a, b) => Number(a.status === 'online') - Number(b.status === 'online') || a.hostname.localeCompare(b.hostname))
  return (
    <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel text-sm">
      {rows.map(d => {
        const reading = d.status === 'online' ? now.get(d.id) : undefined
        return (
          <li key={d.id} className="flex flex-wrap items-center gap-x-5 gap-y-1 px-6 py-3">
            <span className="min-w-0 flex-1 basis-44 font-medium [overflow-wrap:anywhere]"><DeviceLink tenantId={tenantId} deviceId={d.id}>{d.hostname}</DeviceLink></span>{' '}
            {([['CPU', reading?.last_cpu_load], ['Memory', reading?.last_memory_used_pct]] as const).map(([name, pct]) =>
              pct != null && <span key={name} className={cn('tabular-nums', loadColor(pct))}>{name} {Math.round(pct)}%</span>)}{' '}
            {d.status === 'online' && d.uptime_seconds != null && <span className="text-text-muted max-sm:hidden">up {formatUptime(d.uptime_seconds)}</span>}{' '}
            <DeviceStatus status={d.status} />
          </li>
        )
      })}
    </ul>
  )
}

export function SiteDetail({ tenantId, siteId }: { tenantId: string; siteId: string }) {
  const { user } = useAuth()
  const client = useQueryClient()
  const navigate = useNavigate()
  const [tab, setTab] = useState<(typeof TABS)[number]>('Devices')
  const [editing, setEditing] = useState(false)
  const { data: site, error, refetch } = useQuery({
    queryKey: ['sites', tenantId, siteId],
    queryFn: () => sitesApi.get(tenantId, siteId),
    refetchInterval: 60000,
    retry: false,
  })
  const back = <Link to="/tenants/$tenantId/sites" params={{ tenantId }} className="text-sm text-accent hover:underline">All sites</Link>
  if (!site) {
    const gone = error instanceof AxiosError && error.response?.status === 404
    return (
      <>
        {back}
        {!error ? <p role="status" className="mt-4 text-text-secondary">Loading the site…</p>
          : gone ? <p className="mt-4">This site doesn’t exist, or was deleted.</p> : (
            <p role="alert" className="mt-4">
              {getErrorMessage(error, 'The site did not load.')}{' '}
              <Button size="sm" variant="secondary" onClick={() => void refetch()}>Try again</Button>
            </p>
          )}
      </>
    )
  }
  const remove = async () => {
    const moved = site.device_count ? ` ${counted(site.device_count, 'device', 'devices')} will have no site.` : ''
    if (!await confirmAction('Delete this site? This can’t be undone.' + moved, site.name)) return
    try {
      await sitesApi.delete(tenantId, siteId)
      void client.invalidateQueries({ queryKey: ['sites', tenantId], exact: true })
      void navigate({ to: '/tenants/$tenantId/sites', params: { tenantId } })
    } catch (err) {
      toast({ title: 'The site was not deleted', description: getErrorMessage(err), variant: 'destructive' })
    }
  }
  return (
    <>
      {back}
      <div className="device-head mb-6 mt-2">
        <div>
          <PageHeader>{site.name}</PageHeader>
          <div className="device-facts">
            <span className={onlineColor(site)}>{onlineWords(site)}</span>
            {site.alert_count > 0 && <span className="text-error">{counted(site.alert_count, 'alert', 'alerts')}</span>}
            {site.address && <span>{site.address}</span>}
            {site.latitude != null && site.longitude != null && <span>{site.latitude}, {site.longitude}</span>}
            {site.elevation != null && <span>{site.elevation} m up</span>}
          </div>
          {site.notes && <p className="mt-2 max-w-prose text-sm text-text-secondary">{site.notes}</p>}
        </div>
        {canWrite(user) && <Button variant="secondary" onClick={() => setEditing(true)}>Edit site</Button>}
      </div>
      <div role="group" aria-label="Part of the site" className="place-tabs">
        {TABS.map(t => <button key={t} type="button" aria-pressed={tab === t} onClick={() => setTab(t)}>{t}</button>)}
      </div>
      {tab === 'Devices' && <Devices tenantId={tenantId} siteId={siteId} />}
      {tab === 'Sectors' && <SiteSectors tenantId={tenantId} siteId={siteId} />}
      {tab === 'Links' && <WirelessLinksTable tenantId={tenantId} siteId={siteId} />}
      {tab === 'Alerts' && <SiteAlerts tenantId={tenantId} siteId={siteId} />}
      {editing && (
        <SiteForm tenantId={tenantId} site={site} onClose={() => setEditing(false)} onDelete={canDelete(user) ? () => void remove() : undefined} />
      )}
    </>
  )
}
