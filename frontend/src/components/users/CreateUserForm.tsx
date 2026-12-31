import { NativeSelect } from '@/components/ui/native-select'
import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { usersApi } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { ROLE_ABOUT, ROLE_LABELS } from './roles'
import { toast } from '@/components/ui/toast'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog'

interface Props {
  full?: boolean
  managed: boolean
  superAdmin: boolean
  tenantId: string
  open: boolean
  onClose: () => void
}

export function CreateUserForm({ tenantId, open, onClose, managed, superAdmin, full }: Props) {
  const [internal, setInternal] = useState(false)
  const clientIT = managed && !(superAdmin && internal)
  const queryClient = useQueryClient()
  const [form, setForm] = useState({ name: '', email: '', password: '', role: 'viewer' })
  const [error, setError] = useState<string | null>(null)

  const mutation = useMutation({
    mutationFn: () => usersApi.create(tenantId, { ...form, client_it: clientIT }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['users', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['tenants'] })
      toast({ title: `User "${form.email}" created` })
      handleClose()
    },
    onError: (err: unknown) => {
      // A list of field errors is not a sentence to show.
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      setError(typeof detail === 'string' ? detail : getErrorMessage(err, 'The user was not added.'))
    },
  })

  const handleClose = () => {
    setInternal(false)
    setForm({ name: '', email: '', password: '', role: 'viewer' })
    setError(null)
    onClose()
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.name.trim() || !form.email.trim() || !form.password.trim()) {
      setError('All fields are required')
      return
    }
    if (form.password.length < 8) {
      setError('Password must be at least 8 characters')
      return
    }
    setError(null)
    mutation.mutate()
  }

  return (
    <Dialog open={open} onOpenChange={(o) => !o && handleClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Add User</DialogTitle>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-5 text-sm">
          <div>
            <Label htmlFor="user-name">Full Name</Label>
            <Input
              id="user-name"
              className="mt-2"
              value={form.name}
              onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
              placeholder="Jane Smith"
              autoFocus
            />
          </div>
          <div>
            <Label htmlFor="user-email">Email</Label>
            <Input
              id="user-email"
              className="mt-2"
              type="email"
              value={form.email}
              onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))}
              placeholder="jane@example.com"
            />
          </div>
          <div>
            <Label htmlFor="user-password">Password</Label>
            <Input
              id="user-password"
              className="mt-2"
              autoComplete="new-password"
              type="password"
              value={form.password}
              onChange={(e) => setForm((f) => ({ ...f, password: e.target.value }))}
              placeholder="At least 8 characters"
            />
            <p className="mt-2 text-text-secondary">TOD sends no email. Give them this password yourself.</p>
          </div>
          {managed &&
            (superAdmin ? (
              <Label>
                Account type
                <NativeSelect
                  className="mt-2 w-full"
                  value={clientIT ? 'client' : 'internal'}
                  onChange={(e) => {
                    setInternal(e.target.value === 'internal')
                    setForm((f) => ({ ...f, role: 'viewer' }))
                  }}
                >
                  <option value="client">Client IT</option>
                  <option value="internal">Internal staff</option>
                </NativeSelect>
              </Label>
            ) : (
              <p>Client IT account</p>
            ))}
          <div>
            <Label htmlFor="user-role">Role</Label>
            <NativeSelect id="user-role" className="mt-2 w-full" value={form.role} onChange={(e) => setForm((f) => ({ ...f, role: e.target.value }))}>
              {(clientIT ? ['operator', 'viewer'] : ['tenant_admin', 'operator', 'viewer']).map((r) => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
            </NativeSelect>
            <p className="mt-2 text-text-secondary">{ROLE_ABOUT[form.role]}</p>
          </div>
          {clientIT && full && (
            <p role="status">
              Both Client IT accounts are in use. Deactivate one before adding a replacement.
            </p>
          )}
          {error && (
            <p className="text-error" role="alert">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={handleClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={mutation.isPending || (clientIT && full)}>
              {mutation.isPending ? 'Adding…' : 'Add User'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
