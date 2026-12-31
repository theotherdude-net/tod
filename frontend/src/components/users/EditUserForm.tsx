import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { toast } from '@/components/ui/toast'
import { usersApi, type UserResponse } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { ROLE_ABOUT, ROLE_LABELS } from './roles'

export function EditUserForm({ tenantId, user, self, typed, onClose }: {
  tenantId: string
  user: UserResponse
  /** Your own account: the name only. */
  self: boolean
  /** Whether this person can be moved between internal staff and Client IT. */
  typed: boolean
  onClose: () => void
}) {
  const client = useQueryClient()
  const [name, setName] = useState(user.name)
  const [role, setRole] = useState(user.role)
  const [clientIT, setClientIT] = useState(user.client_it)
  const roles = clientIT ? ['operator', 'viewer'] : ['tenant_admin', 'operator', 'viewer']
  const changes = {
    ...(name.trim() !== user.name && { name: name.trim() }),
    ...(role !== user.role && { role }),
    ...(clientIT !== user.client_it && { client_it: clientIT }),
  }
  const access = 'role' in changes || 'client_it' in changes
  const save = useMutation({
    mutationFn: () => usersApi.update(tenantId, user.id, changes),
    onSuccess: () => {
      for (const key of [['users', tenantId], ['tenants']]) void client.invalidateQueries({ queryKey: key })
      toast({ title: 'User saved' })
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={open => !open && !save.isPending && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Edit user</DialogTitle>
          <DialogDescription>{user.email}</DialogDescription>
        </DialogHeader>
        <form className="space-y-5 text-sm" onSubmit={async e => {
          e.preventDefault()
          if (changes.role !== 'tenant_admin' || await confirmAction(`Make ${user.email} an administrator? They can then add and remove users.`, user.email, 'Make administrator'))
            save.mutate()
        }}>
          <div>
            <Label htmlFor="edit-user-name">Name</Label>
            <Input id="edit-user-name" className="mt-2" required value={name} onChange={e => setName(e.target.value)} />
          </div>
          {typed && !self && user.role !== 'tenant_admin' && (
            <div>
              <Label htmlFor="edit-user-type">Account type</Label>
              <NativeSelect id="edit-user-type" className="mt-2 w-full" value={clientIT ? 'client' : 'internal'} onChange={e => {
                const on = e.target.value === 'client'
                setClientIT(on)
                if (on && role === 'tenant_admin') setRole('viewer')
              }}>
                <option value="client">Client IT</option>
                <option value="internal">Internal staff</option>
              </NativeSelect>
            </div>
          )}
          {!self && user.role !== 'super_admin' && (
            <div>
              <Label htmlFor="edit-user-role">Role</Label>
              <NativeSelect id="edit-user-role" className="mt-2 w-full" value={role} onChange={e => setRole(e.target.value)}>
                {roles.map(r => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
              </NativeSelect>
              <p className="mt-2 text-text-secondary">{ROLE_ABOUT[role]}</p>
            </div>
          )}
          {access && <p className="text-warning">Saving signs them out. They sign in again with the new access.</p>}
          {save.isError && <p role="alert" className="text-error">{getErrorMessage(save.error, 'The user was not saved.')}</p>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" disabled={save.isPending} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending || !name.trim() || !Object.keys(changes).length}>{save.isPending ? 'Saving…' : 'Save'}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
