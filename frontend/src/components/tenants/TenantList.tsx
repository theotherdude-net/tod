import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { tenantsApi, type TenantResponse } from '@/lib/api'
import { isSuperAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { counted, formatDate } from '@/lib/utils'
import { OrganizationForm } from './OrganizationForm'

const SHOWN = 50
// Holds the installation's own records. It is not anybody's organization.
const SYSTEM_TENANT_ID = '00000000-0000-0000-0000-000000000000'

export function TenantList() {
  const { user } = useAuth()
  const client = useQueryClient()
  const root = isSuperAdmin(user)
  const [form, setForm] = useState<TenantResponse | 'new' | null>(null)
  const [term, setTerm] = useState('')
  const organizations = useQuery({
    queryKey: ['tenants'],
    queryFn: tenantsApi.list,
    select: data => data.filter(t => t.id !== SYSTEM_TENANT_ID),
    retry: false,
  })
  const remove = useMutation({
    mutationFn: (id: string) => tenantsApi.delete(id),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['tenants'] })
      toast({ title: 'Organization deleted' })
    },
  })
  const found = organizations.data?.filter(t => `${t.name} ${t.description ?? ''} ${t.contact_email ?? ''}`.toLowerCase().includes(term.trim().toLowerCase())) ?? []
  return (
    <>
      <PageHeader>Organizations</PageHeader>
      <p className="mt-2 text-text-secondary">Each one keeps its devices, users and records to itself.</p>
      {root && <Button className="mt-5" onClick={() => setForm('new')}>New Organization</Button>}
      <div className="mt-6 space-y-3 text-sm">
        {organizations.isError && (
          <p role="alert">
            {getErrorMessage(organizations.error, 'The organizations did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void organizations.refetch()}>Try again</Button>
          </p>
        )}
        {remove.isError && <p role="alert" className="text-error">{getErrorMessage(remove.error, 'The organization was not deleted.')}</p>}
        {(organizations.data?.length ?? 0) > 10 && (
          <Input type="search" aria-label="Find an organization" placeholder="Name" className="max-w-80" value={term} onChange={e => setTerm(e.target.value)} />
        )}
        {organizations.isPending ? <p role="status" className="text-text-secondary">Loading organizations…</p>
          : organizations.data && (found.length ? (
            <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
              {found.slice(0, SHOWN).map(t => (
                <li key={t.id} className="grid items-center gap-x-6 gap-y-2 px-6 py-3 sm:grid-cols-[minmax(0,1fr)_7rem_7rem] lg:grid-cols-[minmax(0,1fr)_7rem_7rem_11rem_9rem]">
                  <div className="min-w-0 [overflow-wrap:anywhere]">
                    <Link to="/tenants/$tenantId" params={{ tenantId: t.id }} className="font-medium hover:underline">{t.name}</Link>
                    {(t.description || t.contact_email) && <p className="text-text-secondary">{t.description || t.contact_email}</p>}
                  </div>
                  <Link to="/tenants/$tenantId/devices" params={{ tenantId: t.id }} className="text-text-secondary hover:underline">{counted(t.device_count, 'device', 'devices')}</Link>
                  <Link to="/tenants/$tenantId/users" params={{ tenantId: t.id }} className="text-text-secondary hover:underline">{counted(t.user_count, 'user', 'users')}</Link>
                  <span className="text-text-muted">Since {formatDate(t.created_at)}</span>
                  {root && (
                    <span className="flex gap-1 lg:justify-end">
                      <Button size="sm" variant="ghost" aria-label={'Edit ' + t.name} onClick={() => setForm(t)}>Edit</Button>
                      <Button size="sm" variant="ghost" aria-label={'Delete ' + t.name} disabled={remove.isPending} onClick={async () => {
                        const message =
                          `Delete organization "${t.name}"? This will permanently delete all users and devices. ` +
                          "Backups on disk and the organization's encryption key are not removed."
                        if (await confirmAction(message, t.name, 'Delete organization')) remove.mutate(t.id)
                      }}>Delete</Button>
                    </span>
                  )}
                </li>
              ))}
            </ul>
          ) : <p className="text-text-secondary">{term ? 'No organization matches.' : 'No organizations yet.'}</p>)}
        {found.length > SHOWN && <p className="text-text-muted">Showing {SHOWN} of {found.length}. Type part of a name to find the others.</p>}
      </div>
      {form && <OrganizationForm organization={form === 'new' ? undefined : form} onClose={() => setForm(null)} />}
    </>
  )
}
