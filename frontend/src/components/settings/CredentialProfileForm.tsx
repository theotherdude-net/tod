import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  credentialProfilesApi,
  type CredentialProfileResponse,
  type CredentialProfileCreate,
  type CredentialProfileUpdate,
} from '@/lib/api'
import { toast } from 'sonner'
import { counted } from '@/lib/utils'
import { SshKeyFields } from './SshKeyFields'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { DialogFooter } from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

export type CredentialType = 'routeros' | 'ssh_key' | 'snmp_v2c' | 'snmp_v3'
const TYPE_LABELS: Record<CredentialType, string> = {
  routeros: 'RouterOS',
  ssh_key: 'SSH key',
  snmp_v2c: 'SNMP v2c',
  snmp_v3: 'SNMP v3',
}
const ALL_TYPES = Object.keys(TYPE_LABELS) as CredentialType[]
type SecurityLevel = 'no_auth_no_priv' | 'auth_no_priv' | 'auth_priv'

const SECURITY_LEVELS: { value: SecurityLevel; label: string }[] = [
  { value: 'no_auth_no_priv', label: 'No Auth, No Privacy' },
  { value: 'auth_no_priv', label: 'Auth, No Privacy' },
  { value: 'auth_priv', label: 'Auth and Privacy' },
]

const AUTH_PROTOCOLS = ['SHA256', 'SHA384', 'SHA512'] as const
const PRIVACY_PROTOCOLS = ['AES128', 'AES256'] as const

interface Props {
  tenantId: string
  /** The saved profile being changed. Leave out to create one. */
  editing?: CredentialProfileResponse | null
  /** The kinds that fit where the form is shown. The first is offered. */
  types?: CredentialType[]
  onSaved: (profile: CredentialProfileResponse) => void
  onCancel: () => void
}

/** The fields and save action for one shared credential. Secrets are sent and never read back. */
export function CredentialProfileForm({
  tenantId,
  editing = null,
  types = ALL_TYPES,
  onSaved,
  onCancel,
}: Props) {
  const queryClient = useQueryClient()
  const [form, setForm] = useState<CredentialProfileCreate>(
    editing
      ? {
          name: editing.name,
          description: editing.description ?? '',
          credential_type: editing.credential_type,
        }
      : { name: '', credential_type: types[0] },
  )

  function updateForm(updates: Partial<CredentialProfileCreate>) {
    setForm((prev) => ({ ...prev, ...updates }))
  }

  const [refusal, setRefusal] = useState('')

  const [saving, setSaving] = useState(false)
  const [replacing, setReplacing] = useState(false)
  const credType = form.credential_type as CredentialType
  const needsKey = credType === 'ssh_key' && (!editing || replacing)
  const keyIncomplete = needsKey && (!form.username?.trim() || !form.private_key?.trim() || form.password === '')

  function metadataChanges(saved: CredentialProfileResponse): CredentialProfileUpdate {
    const changes: CredentialProfileUpdate = {}
    if (form.name !== saved.name) changes.name = form.name
    if (form.description !== (saved.description ?? '')) changes.description = form.description
    return changes
  }

  async function handleSave() {
    if (saving || keyIncomplete || !form.name.trim()) return
    setSaving(true)
    setRefusal('')
    // Keep key material and passphrases out of the shared mutation cache.
    try {
      const payload: CredentialProfileCreate = { ...form }
      for (const key of Object.keys(payload) as (keyof CredentialProfileCreate)[]) {
        if (payload[key] === '' || payload[key] === undefined) delete payload[key]
      }
      if (needsKey) payload.username = form.username?.trim()
      if (editing?.description && form.description === '') payload.description = ''
      const metadataOnly = editing && !Object.keys(payload).some(
        (key) => !['name', 'description', 'credential_type'].includes(key),
      )
      const profile = editing
        ? await credentialProfilesApi.update(tenantId, editing.id, metadataOnly ? metadataChanges(editing) : payload)
        : await credentialProfilesApi.create(tenantId, payload)
      void queryClient.invalidateQueries({ queryKey: ['credential-profiles', tenantId] })
      toast.success(editing ? 'Device credential updated' : 'Device credential created')
      onSaved(profile)
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      setRefusal(typeof detail === 'string' ? detail : 'Failed to save device credential')
    } finally {
      setSaving(false)
    }
  }

  const secLevel = (form.security_level ?? 'no_auth_no_priv') as SecurityLevel

  return (
    <>
      <div className="space-y-4 py-2">
        {/* Credential type */}
        {(editing || types.length > 1) && (
        <div>
          <Label htmlFor="credential-credential-type" className="text-xs">Type</Label>
          <Select
            value={form.credential_type}
            onValueChange={(v) => {
              setRefusal('')
              setForm((prev) => ({
                name: prev.name,
                description: prev.description,
                credential_type: v,
              }))
            }}
            disabled={!!editing || saving}
          >
            <SelectTrigger id="credential-credential-type" className="mt-1">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(editing ? ALL_TYPES : types).map((type) => (
                <SelectItem key={type} value={type}>
                  {TYPE_LABELS[type]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        )}

        {/* Name */}
        <div>
          <Label htmlFor="credential-profile-name" className="text-xs">Name</Label>
          <Input id="credential-profile-name"
            value={form.name}
            onChange={(e) => updateForm({ name: e.target.value })}
            placeholder="e.g. monitoring-readonly"
            className="mt-1"
          />
        </div>

        {/* Description */}
        <div>
          <Label htmlFor="credential-description" className="text-xs">
            Description <span className="text-text-muted font-normal">(optional)</span>
          </Label>
          <Input id="credential-description"
            value={form.description ?? ''}
            onChange={(e) => updateForm({ description: e.target.value })}
            placeholder="Brief description of this device credential"
            className="mt-1"
          />
        </div>

        {credType === 'ssh_key' && editing && (
          <div className="space-y-2 text-sm">
            <p className="text-xs text-text-secondary">Current key fingerprint</p>
            <code className="block break-all text-xs">{editing.ssh_public_key_fingerprint ?? 'Unavailable'}</code>
            {replacing ? (
              <p className="text-text-secondary" role="status">
                This changes the SSH login for {counted(editing.device_count, 'device', 'devices')}.
                Enter the new key and any fallback password you want to keep.
              </p>
            ) : (
              <Button type="button" variant="outline" size="sm" onClick={() => setReplacing(true)}>
                Replace key
              </Button>
            )}
          </div>
        )}
        {needsKey && <SshKeyFields form={form} update={updateForm} />}

        {/* RouterOS fields */}
        {credType === 'routeros' && (
          <>
            <div>
              <Label htmlFor="credential-username" className="text-xs">Username</Label>
              <Input id="credential-username"
                value={form.username ?? ''}
                onChange={(e) => updateForm({ username: e.target.value })}
                placeholder={editing ? 'Leave blank to keep current' : 'admin'}
                className="mt-1"
              />
            </div>
            <div>
              <Label htmlFor="credential-password" className="text-xs">Password</Label>
              <Input id="credential-password"
                type="password"
                value={form.password ?? ''}
                onChange={(e) => updateForm({ password: e.target.value })}
                placeholder={editing ? 'Leave blank to keep current' : ''}
                className="mt-1"
              />
            </div>
          </>
        )}

        {/* SNMP v2c fields */}
        {credType === 'snmp_v2c' && (
          <div>
            <Label htmlFor="credential-community-string" className="text-xs">Community String</Label>
            <Input id="credential-community-string"
              value={form.community ?? ''}
              onChange={(e) => updateForm({ community: e.target.value })}
              placeholder={editing ? 'Leave blank to keep current' : 'public'}
              className="mt-1"
            />
          </div>
        )}

        {/* SNMP v3 fields */}
        {credType === 'snmp_v3' && (
          <>
            <div>
              <Label htmlFor="credential-security-name" className="text-xs">Security Name</Label>
              <Input id="credential-security-name"
                value={form.username ?? ''}
                onChange={(e) => updateForm({ username: e.target.value })}
                placeholder={editing ? 'Leave blank to keep current' : 'snmpuser'}
                className="mt-1"
              />
            </div>

            <div>
              <Label htmlFor="credential-security-level" className="text-xs">Security Level</Label>
              <Select
                value={form.security_level ?? 'no_auth_no_priv'}
                onValueChange={(v) =>
                  // A level that uses no passphrase, or one fewer, does not keep the old ones.
                  updateForm({
                    security_level: v,
                    ...(v === 'no_auth_no_priv' && {
                      auth_protocol: undefined,
                      auth_passphrase: undefined,
                    }),
                    ...(v !== 'auth_priv' && {
                      priv_protocol: undefined,
                      priv_passphrase: undefined,
                    }),
                  })
                }
              >
                <SelectTrigger id="credential-security-level" className="mt-1">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {SECURITY_LEVELS.map((sl) => (
                    <SelectItem key={sl.value} value={sl.value}>
                      {sl.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Auth fields (auth_no_priv or auth_priv) */}
            {(secLevel === 'auth_no_priv' || secLevel === 'auth_priv') && (
              <>
                <div>
                  <Label htmlFor="credential-auth-protocol" className="text-xs">Auth Protocol</Label>
                  <Select
                    value={form.auth_protocol ?? 'SHA256'}
                    onValueChange={(v) => updateForm({ auth_protocol: v })}
                  >
                    <SelectTrigger id="credential-auth-protocol" className="mt-1">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {AUTH_PROTOCOLS.map((p) => (
                        <SelectItem key={p} value={p}>
                          {p}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div>
                  <Label htmlFor="credential-auth-passphrase" className="text-xs">Auth Passphrase</Label>
                  <Input id="credential-auth-passphrase"
                    type="password"
                    value={form.auth_passphrase ?? ''}
                    onChange={(e) => updateForm({ auth_passphrase: e.target.value })}
                    placeholder={editing ? 'Leave blank to keep current' : ''}
                    className="mt-1"
                  />
                </div>
              </>
            )}

            {/* Privacy fields (auth_priv only) */}
            {secLevel === 'auth_priv' && (
              <>
                <div>
                  <Label htmlFor="credential-privacy-protocol" className="text-xs">Privacy Protocol</Label>
                  <Select
                    value={form.priv_protocol ?? 'AES128'}
                    onValueChange={(v) => updateForm({ priv_protocol: v })}
                  >
                    <SelectTrigger id="credential-privacy-protocol" className="mt-1">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {PRIVACY_PROTOCOLS.map((p) => (
                        <SelectItem key={p} value={p}>
                          {p}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div>
                  <Label htmlFor="credential-privacy-passphrase" className="text-xs">Privacy Passphrase</Label>
                  <Input id="credential-privacy-passphrase"
                    type="password"
                    value={form.priv_passphrase ?? ''}
                    onChange={(e) => updateForm({ priv_passphrase: e.target.value })}
                    placeholder={editing ? 'Leave blank to keep current' : ''}
                    className="mt-1"
                  />
                </div>
              </>
            )}
          </>
        )}
      </div>

      {refusal && (
        <p role="alert" className="text-sm text-error">
          {refusal}
        </p>
      )}

      <DialogFooter>
        <Button type="button" variant="outline" disabled={saving} onClick={onCancel}>
          Cancel
        </Button>
        <Button type="button" onClick={handleSave} disabled={!form.name.trim() || saving || keyIncomplete}>
          {saving ? 'Saving...' : replacing ? 'Replace SSH key' :
            editing ? 'Update device credential' : 'Create device credential'}
        </Button>
      </DialogFooter>
    </>
  )
}
