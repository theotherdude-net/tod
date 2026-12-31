import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Input } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { usersApi, type UserResponse } from '@/lib/api'
import { isSuperAdmin, isTenantAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { cn, formatDateTime } from '@/lib/utils'
import { CreateUserForm } from './CreateUserForm'
import { EditUserForm } from './EditUserForm'
import { ROLE_LABELS } from './roles'

const SHOWN = 50

export function UserList({ tenantId }: { tenantId: string }) {
  const { user: me } = useAuth()
  const client = useQueryClient()
  const admin = isTenantAdmin(me)
  const superAdmin = isSuperAdmin(me)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<UserResponse>()
  const [term, setTerm] = useState('')
  const users = useQuery({ queryKey: ['users', tenantId], queryFn: () => usersApi.list(tenantId), retry: false })
  // Set for an organization whose people are a customer's own, which has a limit of its own.
  const seats = useQuery({ queryKey: ['users', tenantId, 'client-it'], queryFn: () => usersApi.seats(tenantId), enabled: admin, retry: false })
  const change = useMutation({
    mutationFn: async ({ run }: { run: () => Promise<unknown>; done: string }) => { await run() },
    onSuccess: (_, { done }) => {
      toast({ title: done })
      for (const key of [['users', tenantId], ['tenants']]) void client.invalidateQueries({ queryKey: key })
    },
  })
  const found = users.data?.filter(u => `${u.name} ${u.email}`.toLowerCase().includes(term.trim().toLowerCase())) ?? []
  return (
    <>
      <PageHeader>Users &amp; access</PageHeader>
      <p className="mt-2 text-text-secondary">
        Who can sign in to this organization, and what they may do.
        {seats.data && ` Client IT: ${seats.data.used} of ${seats.data.limit} accounts in use across this customer’s sites.`}
      </p>
      {admin && <Button className="mt-5" disabled={seats.data === undefined} onClick={() => setAdding(true)}>Add User</Button>}
      <div className="mt-6 space-y-3 text-sm">
        {seats.isError && (
          <p role="alert">
            {getErrorMessage(seats.error, 'The account limits did not load.')} Until they do, nobody can be added.{' '}
            <Button size="sm" variant="secondary" onClick={() => void seats.refetch()}>Try again</Button>
          </p>
        )}
        {users.isError && (
          <p role="alert">
            {getErrorMessage(users.error, 'The users did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void users.refetch()}>Try again</Button>
          </p>
        )}
        {change.isError && <p role="alert" className="text-error">{getErrorMessage(change.error, 'That did not go through.')}</p>}
        {(users.data?.length ?? 0) > 10 && (
          <Input type="search" aria-label="Find a user" placeholder="Name or email" className="max-w-80" value={term} onChange={e => setTerm(e.target.value)} />
        )}
        {users.isPending ? <p role="status" className="text-text-secondary">Loading users…</p>
          : users.data && (found.length ? (
            <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
              {found.slice(0, SHOWN).map(u => {
                const self = u.id === me?.id
                // Your own access and a super admin's are changed by somebody else.
                const mine = admin && (u.role !== 'super_admin' || superAdmin)
                return (
                  <li key={u.id} className="grid items-center gap-x-6 gap-y-2 px-6 py-3 sm:grid-cols-[minmax(0,1fr)_9rem] lg:grid-cols-[minmax(0,1fr)_9rem_13rem_13rem]">
                    <div className={cn('min-w-0 [overflow-wrap:anywhere]', !u.is_active && 'text-text-muted')}>
                      <p><span className="font-medium">{u.name}</span>{self && <span className="text-text-muted"> (you)</span>}</p>
                      <p className="text-text-secondary">{u.email}</p>
                    </div>
                    <div>
                      <p>{ROLE_LABELS[u.role] ?? u.role}</p>
                      {u.client_it && <p className="text-text-secondary">Client IT</p>}
                    </div>
                    <p className="text-text-secondary">
                      {!u.is_active ? 'Deactivated' : u.last_login ? 'Last here ' + formatDateTime(u.last_login) : 'Never signed in'}
                    </p>
                    <div className="flex gap-1 empty:hidden lg:justify-end">
                      {mine && u.is_active && <Button size="sm" variant="ghost" aria-label={'Edit ' + u.name} onClick={() => setEditing(u)}>Edit</Button>}
                      {mine && !self && (u.is_active ? (
                        <Button size="sm" variant="ghost" aria-label={'Deactivate ' + u.name} disabled={change.isPending} onClick={async () => {
                          if (await confirmAction(`Deactivate ${u.email}? They are signed out at once and cannot sign in until you reactivate them.`, undefined, 'Deactivate'))
                            change.mutate({ run: () => usersApi.deactivate(tenantId, u.id), done: u.name + ' deactivated' })
                        }}>Deactivate</Button>
                      ) : (
                        <Button size="sm" variant="ghost" aria-label={'Reactivate ' + u.name} disabled={change.isPending} onClick={async () => {
                          if (await confirmAction(`Let ${u.email} sign in again as ${ROLE_LABELS[u.role]}?`, undefined, 'Reactivate'))
                            change.mutate({ run: () => usersApi.update(tenantId, u.id, { is_active: true }), done: u.name + ' reactivated' })
                        }}>Reactivate</Button>
                      ))}
                    </div>
                  </li>
                )
              })}
            </ul>
          ) : <p className="text-text-secondary">{term ? 'No user matches.' : 'No users yet.'}</p>)}
        {found.length > SHOWN && <p className="text-text-muted">Showing {SHOWN} of {found.length}. Type part of a name to find the others.</p>}
      </div>
      <CreateUserForm
        key={tenantId}
        full={!!seats.data && seats.data.used >= seats.data.limit}
        managed={!!seats.data}
        superAdmin={superAdmin}
        tenantId={tenantId}
        open={adding}
        onClose={() => setAdding(false)}
      />
      {editing && (
        <EditUserForm tenantId={tenantId} user={editing} self={editing.id === me?.id} typed={superAdmin && !!seats.data} onClose={() => setEditing(undefined)} />
      )}
    </>
  )
}
