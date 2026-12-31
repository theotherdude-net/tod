import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ChevronRight } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { sitesApi, tenantsApi } from '@/lib/api'
import { isSuperAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { formatDate } from '@/lib/utils'
import { OrganizationForm } from './OrganizationForm'

const row = 'flex items-center gap-4 px-6 py-3.5 hover:bg-elevated/60'

/** One organization, and the way to its devices, sites and users. */
export function OrganizationPage({ tenantId }: { tenantId: string }) {
  const { user } = useAuth()
  const [editing, setEditing] = useState(false)
  const organization = useQuery({ queryKey: ['tenants', tenantId], queryFn: () => tenantsApi.get(tenantId), retry: false })
  const sites = useQuery({ queryKey: ['sites', tenantId], queryFn: () => sitesApi.list(tenantId), retry: false })
  const it = organization.data
  const count = (label: string, value: number | string) => (
    <>
      <span className="flex-1 font-medium">{label}</span>
      <span className="tabular-nums text-text-secondary">{value}</span>
      <ChevronRight aria-hidden className="size-4 text-text-muted" />
    </>
  )
  return (
    <>
      <PageHeader>{it?.name ?? 'Organization'}</PageHeader>
      {it ? (
        <>
          <p className="mt-2 text-text-secondary">{it.description || 'Since ' + formatDate(it.created_at)}</p>
          {isSuperAdmin(user) && <Button className="mt-5" variant="secondary" onClick={() => setEditing(true)}>Edit</Button>}
          <div className="mt-6 divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel text-sm">
            <Link to="/tenants/$tenantId/devices" params={{ tenantId }} className={row}>{count('Devices', it.device_count)}</Link>
            <Link to="/tenants/$tenantId/sites" params={{ tenantId }} className={row}>{count('Sites', sites.data?.sites.length ?? (sites.isError ? 'Not known' : '…'))}</Link>
            <Link to="/tenants/$tenantId/users" params={{ tenantId }} className={row}>{count('Users & access', it.user_count)}</Link>
          </div>
        </>
      ) : organization.isError ? (
        <p role="alert" className="mt-6 text-sm">
          {getErrorMessage(organization.error, 'The organization did not load.')}{' '}
          <Button size="sm" variant="secondary" onClick={() => void organization.refetch()}>Try again</Button>
        </p>
      ) : <p role="status" className="mt-6 text-sm text-text-secondary">Loading…</p>}
      {editing && it && <OrganizationForm organization={it} onClose={() => setEditing(false)} />}
    </>
  )
}
