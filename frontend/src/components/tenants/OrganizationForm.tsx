import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { toast } from '@/components/ui/toast'
import { tenantsApi, type TenantResponse } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'

export function OrganizationForm({ organization, onClose }: { organization?: TenantResponse; onClose: () => void }) {
  const client = useQueryClient()
  const [name, setName] = useState(organization?.name ?? '')
  const [description, setDescription] = useState(organization?.description ?? '')
  const save = useMutation({
    mutationFn: () => {
      // Emptying the description is a change too.
      const data = { name: name.trim(), description: description.trim() }
      return organization ? tenantsApi.update(organization.id, data) : tenantsApi.create({ ...data, description: data.description || undefined })
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['tenants'] })
      toast({ title: organization ? 'Organization saved' : `Organization "${name.trim()}" created` })
      onClose()
    },
  })
  const doing = organization ? 'Saving…' : 'Creating…'
  return (
    <Dialog open onOpenChange={open => !open && !save.isPending && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{organization ? 'Edit organization' : 'New organization'}</DialogTitle>
          {!organization && (
            <DialogDescription>
              Use Sites for branches of one company. Create an organization for a separate set of users,
              devices and records. For your company or an affiliate, select Owned in About → License.
            </DialogDescription>
          )}
        </DialogHeader>
        <form className="space-y-5 text-sm" onSubmit={e => { e.preventDefault(); save.mutate() }}>
          <div>
            <Label htmlFor="organization-name">Name</Label>
            <Input id="organization-name" className="mt-2" required autoFocus value={name} onChange={e => setName(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="organization-description">Description</Label>
            <Input id="organization-description" className="mt-2" placeholder="Optional" value={description} onChange={e => setDescription(e.target.value)} />
          </div>
          {save.isError && <p role="alert" className="text-error">{getErrorMessage(save.error, 'The organization was not saved.')}</p>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" disabled={save.isPending} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending || !name.trim()}>{save.isPending ? doing : organization ? 'Save' : 'Create organization'}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
