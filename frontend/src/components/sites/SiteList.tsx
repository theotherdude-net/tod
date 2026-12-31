import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'
import { PageHeader } from '@/components/ui/page-header'
import { sitesApi, type SiteResponse } from '@/lib/api'
import { canWrite, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { counted } from '@/lib/utils'
import { SiteForm } from './SiteForms'
import { onlineColor, onlineWords } from './siteWords'

const ORDERS: Record<string, [words: string, compare: (a: SiteResponse, b: SiteResponse) => number]> = {
  name: ['By name', () => 0],
  trouble: ['Trouble first', (a, b) => (b.device_count - b.online_count) - (a.device_count - a.online_count) || b.alert_count - a.alert_count],
  size: ['Most devices first', (a, b) => b.device_count - a.device_count],
}

export function SiteList({ tenantId }: { tenantId: string }) {
  const { user } = useAuth()
  const [term, setTerm] = useState('')
  const [order, setOrder] = useState('name')
  const [adding, setAdding] = useState(false)
  const sites = useQuery({ queryKey: ['sites', tenantId], queryFn: () => sitesApi.list(tenantId), refetchInterval: 60000, retry: false })
  const all = sites.data?.sites ?? []
  const unassigned = sites.data?.unassigned_count ?? 0
  const find = term.trim().toLowerCase()
  const shown = all.filter(s => `${s.name} ${s.address ?? ''}`.toLowerCase().includes(find))
    .sort((a, b) => ORDERS[order][1](a, b) || a.name.localeCompare(b.name))

  return (
    <>
      <PageHeader>Sites</PageHeader>
      <p className="mt-2 text-text-secondary">The places your devices are: towers, rooftops, offices.</p>
      {canWrite(user) && <Button className="mt-5" onClick={() => setAdding(true)}>New site</Button>}
      {!sites.data ? (
        sites.isError ? (
          <p role="alert" className="mt-6">
            {getErrorMessage(sites.error, 'The sites did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void sites.refetch()}>Try again</Button>
          </p>
        ) : <p role="status" className="mt-6 text-text-secondary">Loading sites…</p>
      ) : !all.length ? <p className="mt-6 text-text-secondary">No sites yet.</p> : (
        <>
          <div className="mt-6 flex flex-wrap gap-2">
            <Input type="search" aria-label="Find a site" placeholder="Name or address" className="w-56" value={term} onChange={e => setTerm(e.target.value)} />
            <NativeSelect aria-label="Sort sites" value={order} onChange={e => setOrder(e.target.value)}>
              {Object.entries(ORDERS).map(([key, [words]]) => <option key={key} value={key}>{words}</option>)}
            </NativeSelect>
          </div>
          {shown.length ? (
            <ul className="mt-4 divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel text-sm">
              {shown.map(s => (
                <li key={s.id}>
                  <Link to="/tenants/$tenantId/sites/$siteId" params={{ tenantId, siteId: s.id }}
                    className="flex flex-wrap items-center gap-x-5 gap-y-1 px-6 py-3.5 hover:bg-elevated/60">
                    <span className="min-w-0 flex-1 basis-48 [overflow-wrap:anywhere]">
                      <span className="font-medium">{s.name}</span>{' '}
                      {s.address && <span className="block text-text-secondary">{s.address}</span>}
                    </span>{' '}
                    {s.alert_count > 0 && <span className="text-error">{counted(s.alert_count, 'alert', 'alerts')}</span>}{' '}
                    <span className={onlineColor(s)}>{onlineWords(s)}</span>
                  </Link>
                </li>
              ))}
            </ul>
          ) : <p className="mt-4 text-text-secondary">No site matches.</p>}
        </>
      )}
      {unassigned > 0 && (
        <p className="mt-4 text-sm text-text-secondary">
          {counted(unassigned, 'device has', 'devices have')} no site. Select them in{' '}
          <Link to="/devices" className="text-accent hover:underline">Devices</Link> to give them one.
        </p>
      )}
      {adding && <SiteForm tenantId={tenantId} onClose={() => setAdding(false)} />}
    </>
  )
}
