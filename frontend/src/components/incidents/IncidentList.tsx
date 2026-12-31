import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { incidentsApi, type Incident } from '@/lib/incidentsApi'
import { isSuperAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { useUIStore } from '@/lib/store'
import { counted, formatDateTime } from '@/lib/utils'
import { lasting, stateColor, STATES } from './incidentWords'

export function IncidentList() {
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const tenant = isSuperAdmin(user) ? selected : user?.tenant_id
  return (
    <>
      <PageHeader>Incidents</PageHeader>
      <p className="mt-2 text-text-secondary">Alerts that belong to one event, together with what changed and what helped before.</p>
      {tenant ? <Incidents key={tenant} tenant={tenant} /> : <p className="mt-6">Choose an organization at the top to see its incidents.</p>}
    </>
  )
}

const STEP = 50
function Incidents({ tenant }: { tenant: string }) {
  const [state, setState] = useState<'open' | 'past'>('open')
  const [limit, setLimit] = useState(STEP)
  const found = useQuery({
    queryKey: ['incidents', tenant, state, limit],
    queryFn: () => incidentsApi.list(tenant, state, limit),
    refetchInterval: 30000,
    placeholderData: (before, query) => (query?.queryKey[2] === state ? before : undefined),
    retry: false,
  })
  return (
    <>
      <div role="group" aria-label="Which incidents" className="place-tabs mt-6">
        {(['open', 'past'] as const).map((s) => (
          <button key={s} type="button" aria-pressed={state === s} onClick={() => { setState(s); setLimit(STEP) }}>
            {s === 'open' ? 'Open' : 'Past'}
          </button>
        ))}
      </div>
      {!found.data ? (
        found.isError ? (
          <p role="alert">
            {getErrorMessage(found.error, 'The incidents did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void found.refetch()}>Try again</Button>
          </p>
        ) : <p role="status" className="text-text-secondary">Loading incidents…</p>
      ) : !found.data.items.length ? (
        <p className="text-text-secondary">{state === 'open' ? 'No open incident. Everything that broke has recovered.' : 'No past incident yet.'}</p>
      ) : (
        <>
          {found.isError && <p role="alert" className="mb-3 text-warning">Could not refresh. This is the last list TOD sent.</p>}
          <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel text-sm">
            {found.data.items.map((i) => <li key={i.id}><Row tenant={tenant} incident={i} /></li>)}
          </ul>
          {found.data.more && (limit < 200
            ? <Button className="mt-3" size="sm" variant="ghost" onClick={() => setLimit((n) => n + STEP)}>Show more</Button>
            : <p className="mt-3 text-sm text-text-muted">Showing the newest 200.</p>)}
        </>
      )}
    </>
  )
}

function Row({ tenant, incident: i }: { tenant: string; incident: Incident }) {
  return (
    <Link to="/tenants/$tenantId/incidents/$incidentId" params={{ tenantId: tenant, incidentId: i.id }}
      className="flex flex-wrap items-baseline gap-x-5 gap-y-1 px-6 py-3.5 hover:bg-elevated/60">
      <span className="min-w-0 flex-1 basis-60 [overflow-wrap:anywhere]">
        <span className="font-medium">{i.title}</span>
        <span className="block text-text-secondary">
          {[i.sites.slice(0, 3).join(', ') + (i.sites.length > 3 ? ` and ${i.sites.length - 3} more` : ''), counted(i.alerts, 'alert', 'alerts')].filter(Boolean).join(' · ')}
        </span>
      </span>
      <span className="text-text-secondary">{formatDateTime(i.opened_at)}</span>
      <span className="text-text-secondary">{lasting(i, new Date().toISOString())}</span>
      <span className={stateColor(i)}>{STATES[i.state]}</span>
    </Link>
  )
}
