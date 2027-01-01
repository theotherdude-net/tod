import { useId, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { credentialProfilesApi, type CredentialProfileResponse } from '@/lib/api'
import { CredentialProfileForm } from '@/components/settings/CredentialProfileForm'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'

interface Props {
  tenantId: string
  value: string
  onChange: (id: string) => void
}

export function SshKeySelect({ tenantId, value, onChange }: Props) {
  const id = useId()
  const [creating, setCreating] = useState(false)
  const client = useQueryClient()
  const queryKey = ['credential-profiles', tenantId, 'ssh_key']
  const keys = useQuery({
    queryKey,
    queryFn: () => credentialProfilesApi.list(tenantId, 'ssh_key'),
    enabled: !!tenantId,
  })
  const choices = (keys.data ?? []).filter((profile) => profile.credential_type === 'ssh_key')
  const selected = choices.find((p) => p.id === value)

  function chooseCreated(profile: CredentialProfileResponse) {
    // A list read that started before the save must not hide the new selection.
    void client.cancelQueries({ queryKey })
    client.setQueryData<CredentialProfileResponse[]>(queryKey, (old) => [
      ...(old ?? []).filter((p) => p.id !== profile.id),
      profile,
    ])
    onChange(profile.id)
    setCreating(false)
  }

  return (
    <div className="min-w-0 space-y-1.5">
      <Label htmlFor={id}>SSH key</Label>
      <div className="flex flex-wrap items-center gap-2">
        <NativeSelect
          id={id}
          value={value}
          aria-describedby={id + '-hint'}
          className="h-8 max-w-full flex-1 basis-40 text-sm"
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">Use RouterOS login</option>
          {value && !selected && <option value={value}>Keep assigned key</option>}
          {choices.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </NativeSelect>
        <Button type="button" size="sm" variant="outline" onClick={() => setCreating(true)}>
          New SSH key
        </Button>
      </div>
      <p id={id + '-hint'} className="text-xs text-text-secondary">
        {value
          ? 'SSH uses this key. Polling keeps the RouterOS login.'
          : 'Optional. Use a separate key for SSH jobs and the browser terminal.'}
      </p>
      {selected?.ssh_public_key_fingerprint && (
        <code className="block break-all text-xs text-text-secondary">
          {selected.ssh_public_key_fingerprint}
        </code>
      )}
      {keys.isError && (
        <p role="alert" className="text-sm text-error">
          Could not load SSH keys.{' '}
          <Button type="button" variant="ghost" size="sm" onClick={() => void keys.refetch()}>
            Try again
          </Button>
        </p>
      )}
      <Dialog open={creating} onOpenChange={setCreating}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>New SSH key</DialogTitle>
            <DialogDescription>
              Save the key for this organization, then save the device to assign it.
            </DialogDescription>
          </DialogHeader>
          <CredentialProfileForm
            tenantId={tenantId}
            types={['ssh_key']}
            onSaved={chooseCreated}
            onCancel={() => setCreating(false)}
          />
        </DialogContent>
      </Dialog>
    </div>
  )
}
