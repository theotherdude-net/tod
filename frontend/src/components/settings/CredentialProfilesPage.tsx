import { PageHeader } from '@/components/ui/page-header'
import { confirmAction } from '@/components/ui/confirm-action'
import { IntegrationPreview } from '@/components/fleet/IntegrationPreview'
import { api } from '@/lib/api'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Input } from '@/components/ui/input'
import { getErrorMessage } from '@/lib/errors'
import { counted } from '@/lib/utils'
import {
  credentialProfilesApi,
  type CredentialProfileResponse,
} from '@/lib/api'
import { useAuth, canWrite, canDelete } from '@/lib/auth'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { CredentialProfileForm } from '@/components/settings/CredentialProfileForm'

// ─── Types ──────────────────────────────────────────────────────────────────

interface CredentialProfilesPageProps {
  tenantId: string
}

// ─── Device credential card ───────────────────────────────────────────────────────────

function ProfileCard({
  profile,
  onEdit,
  onDelete,
  canModify,
  allowDelete,
}: {
  profile: CredentialProfileResponse
  onEdit: (profile: CredentialProfileResponse) => void
  onDelete: (profileId: string) => void
  canModify: boolean
  allowDelete: boolean
}) {
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3">
      <div className="min-w-0 flex-1 basis-48 [overflow-wrap:anywhere]">
        <div className="font-medium">{profile.name}</div>
        {profile.description && <div className="text-text-secondary">{profile.description}</div>}
        {profile.ssh_public_key_fingerprint && (
          <code className="block break-all text-xs text-text-secondary">{profile.ssh_public_key_fingerprint}</code>
        )}
      </div>
      <span className="text-text-muted">{counted(profile.device_count, 'device', 'devices')}</span>
      {canModify && (
        <span className="flex gap-1">
          <Button variant="ghost" size="sm" aria-label={`Edit ${profile.name}`} onClick={() => onEdit(profile)}>Edit</Button>
          {allowDelete && (
            <Button variant="ghost" size="sm" aria-label={`Delete ${profile.name}`} onClick={() => onDelete(profile.id)}>Delete</Button>
          )}
        </span>
      )}
    </li>
  )
}

// ─── Main Component ─────────────────────────────────────────────────────────

export function CredentialProfilesPage({ tenantId }: CredentialProfilesPageProps) {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const userCanWrite = canWrite(user)

  // ─── Data query ─────────────────────────────────────────────────────────

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['credential-profiles', tenantId],
    queryFn: () => credentialProfilesApi.list(tenantId),
    enabled: !!tenantId,
  })

  const profiles = data ?? []
  const routerosProfiles = profiles.filter((p) => p.credential_type === 'routeros')
  const sshProfiles = profiles.filter((p) => p.credential_type === 'ssh_key')
  const snmpProfiles = profiles.filter((p) => p.credential_type.startsWith('snmp_'))

  // ─── Dialog state ───────────────────────────────────────────────────────

  const [dialogOpen, setDialogOpen] = useState(false)
  const [editingProfile, setEditingProfile] = useState<CredentialProfileResponse | null>(null)
  function closeDialog() {
    setDialogOpen(false)
    setEditingProfile(null)
  }

  function openCreateDialog() {
    setEditingProfile(null)
    setDialogOpen(true)
  }

  function handleEdit(profile: CredentialProfileResponse) {
    setEditingProfile(profile)
    setDialogOpen(true)
  }

  // ─── Mutations ──────────────────────────────────────────────────────────

  const deleteMutation = useMutation({
    mutationFn: (profileId: string) => credentialProfilesApi.delete(tenantId, profileId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['credential-profiles', tenantId] })
      toast.success('Device credential deleted')
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      toast.error(typeof detail === 'string' ? detail : 'Cannot delete device credential')
    },
  })

  async function handleDelete(profileId: string) {
    if (
      await confirmAction(
        'Delete this device credential? You can only delete it after removing all device assignments.',
      )
    ) {
      deleteMutation.mutate(profileId)
    }
  }

  // ─── Loading state ──────────────────────────────────────────────────────

  if (isLoading) {
    return (
      <>
        <PageHeader>Device credentials</PageHeader>
        <p role="status" className="mt-2 text-text-secondary">Loading…</p>
      </>
    )
  }

  // ─── Render ─────────────────────────────────────────────────────────────

  return (
    <>
      <PageHeader>Device credentials</PageHeader>
      <p className="mt-2 text-text-secondary">Saved logins TOD uses to reach devices. Change a shared one here and every device that uses it follows.</p>
      {userCanWrite && <Button className="mt-5" onClick={openCreateDialog}>New device credential</Button>}

      <section className="mt-8 text-sm">
        <h2 className="mb-2 text-base font-semibold">Shared device credentials</h2>
        {isError ? (
          <p role="alert">
            {getErrorMessage(error, 'Could not load shared device credentials.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void refetch()}>Try again</Button>
          </p>
        ) : [
          { title: 'RouterOS', items: routerosProfiles },
          ...(sshProfiles.length ? [{ title: 'SSH keys', items: sshProfiles }] : []),
          { title: 'SNMP', items: snmpProfiles },
        ].map(({ title, items }) => (
          <div key={title} className="mb-4">
            {items.length === 0 ? <p className="text-text-secondary">No shared {title} device credentials.</p> : (
              <>
                <h3 className="mb-1.5 text-text-secondary">{title}</h3>
                <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
                  {items.map((p) => (
                    <ProfileCard key={p.id} profile={p} onEdit={handleEdit} onDelete={handleDelete} canModify={userCanWrite} allowDelete={canDelete(user)} />
                  ))}
                </ul>
              </>
            )}
          </div>
        ))}
      </section>
      <CredentialSources key={tenantId} tenantId={tenantId} profiles={profiles} />

      {/* Create / Edit Dialog */}
      <Dialog open={dialogOpen} onOpenChange={(open) => !open && closeDialog()}>
        <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {editingProfile ? 'Edit device credential' : 'New device credential'}
            </DialogTitle>
            <DialogDescription>Devices in this organization can share this login.</DialogDescription>
          </DialogHeader>

          <CredentialProfileForm
            tenantId={tenantId}
            editing={editingProfile}
            onSaved={closeDialog}
            onCancel={closeDialog}
          />
        </DialogContent>
      </Dialog>
    </>
  )
}

/** More rows than this are found by typing. */
const SHOWN = 50

type Assignment = {
  id: string
  hostname: string
  device_type: string
  snmp_version: string | null
  credential_profile_id: string | null
  ssh_credential_profile_id?: string | null
  local: boolean
  integrated: boolean
}
function CredentialSources({
  tenantId,
  profiles,
}: {
  tenantId: string
  profiles: CredentialProfileResponse[]
}) {
  const base = '/api/tenants/' + tenantId
  const sites = useQuery({
    queryKey: ['integration-preview', base + '/integrations'],
    queryFn: async () =>
      (
        await api.get<{ id: string; label: string; managed: boolean; provider: string }[]>(
          base + '/integrations',
        )
      ).data,
  })
  const devices = useQuery({
    queryKey: ['credential-assignments', tenantId],
    queryFn: async () => (await api.get<Assignment[]>(base + '/credential-assignments')).data,
    refetchInterval: 30000,
  })
  const [term, setTerm] = useState('')
  const loginOf = (d: Assignment) => {
    const kind = d.device_type === 'routeros' ? 'RouterOS' : [d.device_type.toUpperCase(), d.snmp_version].filter(Boolean).join(' ')
    const login = d.credential_profile_id
      ? 'shared: ' + (profiles.find((p) => p.id === d.credential_profile_id)?.name ?? 'device credential')
      : d.local ? 'saved on device' : d.integrated ? 'site connection' : 'no login saved'
    const ssh = d.ssh_credential_profile_id
      ? ' · SSH key ' + (profiles.find((p) => p.id === d.ssh_credential_profile_id)?.name ?? 'assigned')
      : ''
    return kind + ', ' + login + (d.integrated && d.local ? ' and site connection' : '') + ssh
  }
  const find = term.trim().toLowerCase()
  const found = (devices.data ?? []).filter((d) => (d.hostname + ' ' + loginOf(d)).toLowerCase().includes(find))
  return (
    <>
      <section className="mt-8 text-sm">
        <h2 className="mb-2 text-base font-semibold">Device assignments</h2>
        <p className="mb-3 text-text-secondary">
          A login saved on one device is separate from the shared device credentials.{' '}
          <Link to="/settings/snmp-profiles" className="text-accent hover:underline">
            SNMP collection templates
          </Link>{' '}
          define what to poll.
        </p>
        {devices.isError ? (
          <p role="alert">
            {getErrorMessage(devices.error, 'Could not load assignments.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void devices.refetch()}>Try again</Button>
          </p>
        ) : !devices.data ? <p role="status" className="text-text-secondary">Loading assignments…</p>
          : !devices.data.length ? <p className="text-text-secondary">No devices.</p> : (
            <>
              {devices.data.length > SHOWN && (
                <Input type="search" aria-label="Find a device" placeholder="Name or login" className="mb-3 w-56" value={term} onChange={(e) => setTerm(e.target.value)} />
              )}
              <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
                {found.slice(0, SHOWN).map((d) => (
                  <li key={d.id} className="flex flex-wrap justify-between gap-x-4 gap-y-0.5 px-6 py-2.5 [overflow-wrap:anywhere]">
                    <Link to="/tenants/$tenantId/devices/$deviceId" params={{ tenantId, deviceId: d.id }} className="font-medium hover:underline">
                      {d.hostname}
                    </Link>
                    <span className={d.local || d.integrated || d.credential_profile_id ? 'text-text-secondary' : 'text-warning'}>{loginOf(d)}</span>
                  </li>
                ))}
              </ul>
              {found.length > SHOWN && <p className="mt-2 text-text-muted">Showing {SHOWN} of {found.length}. Type part of a name to find the others.</p>}
            </>
          )}
      </section>
      <section className="mt-8 text-sm">
        <h2 className="mb-2 text-base font-semibold">Connected services</h2>
        <p className="text-text-secondary">
          Open <a className="text-accent hover:underline" href="/integrations">Connected services</a> to connect Proxmox VE or UniFi and manage fleet devices. Site keys stay private.
        </p>
        <div className="mt-2 text-text-secondary">
          {sites.isError ? getErrorMessage(sites.error, 'Could not load connections.')
            : sites.data?.length === 0 ? 'No connected sites.'
              : sites.data?.map((s) => (
                <p key={s.id}>{s.label}, {s.provider === 'proxmox' ? 'Proxmox VE' : 'UniFi'}, {s.managed ? 'wizard managed' : 'server managed'}</p>
              ))}
        </div>
        <div className="mt-2"><IntegrationPreview tenantId={tenantId} /></div>
      </section>
    </>
  )
}
