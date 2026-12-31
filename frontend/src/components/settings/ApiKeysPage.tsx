import { formatDate, formatDateTime, relativeTime } from '@/lib/utils'
import { NativeSelect } from '@/components/ui/native-select'
import { PageHeader } from '@/components/ui/page-header'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  apiKeysApi,
  sitesApi,
  type ApiKeyCreate,
  type ApiKeyResponse,
  type ApiKeyCreateResponse,
} from '@/lib/api'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Input } from '@/components/ui/input'
import { toast } from '@/components/ui/toast'
import { getErrorMessage } from '@/lib/errors'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog'

const AVAILABLE_SCOPES = [
  { id: 'devices:read', label: 'Devices: Read' },
  { id: 'devices:write', label: 'Devices: Write' },
  { id: 'config:read', label: 'Config: Read' },
  { id: 'config:write', label: 'Config: Write' },
  { id: 'alerts:read', label: 'Alerts: Read' },
  { id: 'alerts:write', label: 'Alerts: Write' },
  { id: 'firmware:write', label: 'Firmware: Write' },
  { id: 'logs:read', label: 'Logs: Read' },
  { id: 'flows:read', label: 'Flows: Read' },
] as const

function stateOf(key: ApiKeyResponse): [words: string, color: string] {
  if (key.revoked_at) return ['Revoked ' + formatDate(key.revoked_at), 'text-text-muted']
  if (key.expires_at && new Date(key.expires_at) <= new Date()) return ['Expired', 'text-error']
  return ['Active', 'text-success']
}

interface ApiKeysPageProps {
  tenantId: string
}

export function ApiKeysPage({ tenantId }: ApiKeysPageProps) {
  const queryClient = useQueryClient()
  const [showCreateDialog, setShowCreateDialog] = useState(false)
  const [newKey, setNewKey] = useState<ApiKeyCreateResponse | null>(null)
  const [copied, setCopied] = useState(false)

  // Create form state
  const [name, setName] = useState('')
  const [selectedScopes, setSelectedScopes] = useState<string[]>([])
  const [expiresAt, setExpiresAt] = useState('')

  const [msp, setMsp] = useState(false)
  const [site, setSite] = useState('')
  const sites = useQuery({
    queryKey: ['msp-sites', tenantId],
    queryFn: () => sitesApi.list(tenantId),
    enabled: !!tenantId && msp && showCreateDialog,
  })
  const validSite = sites.data?.sites.some((s) => s.id === site)
  const today = new Date().toISOString().slice(0, 10)
  const canCreate = msp
    ? validSite && expiresAt > today
    : selectedScopes.length > 0

  const keysQuery = useQuery({
    queryKey: ['api-keys', tenantId],
    queryFn: () => apiKeysApi.list(tenantId),
    enabled: !!tenantId,
    retry: false,
  })

  const createMutation = useMutation({
    mutationFn: (data: ApiKeyCreate) => apiKeysApi.create(tenantId, data),
    onSuccess: (data) => {
      setNewKey(data)
      setShowCreateDialog(false)
      resetForm()
      queryClient.invalidateQueries({ queryKey: ['api-keys', tenantId] })
    },
  })

  const revokeMutation = useMutation({
    mutationFn: (keyId: string) => apiKeysApi.revoke(tenantId, keyId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['api-keys', tenantId] })
    },
  })

  function resetForm() {
    setMsp(false)
    setSite('')
    setName('')
    setSelectedScopes([])
    setExpiresAt('')
  }

  function handleCreate() {
    const data: ApiKeyCreate = {
      name,
      scopes: msp ? ['msp:evidence'] : selectedScopes,
      msp_site_id: msp ? site : undefined,
    }
    if (expiresAt) {
      data.expires_at = new Date(expiresAt).toISOString()
    }
    createMutation.mutate(data)
  }

  function toggleScope(scope: string) {
    setSelectedScopes((prev) =>
      prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope],
    )
  }

  async function copyKey() {
    if (!newKey) return
    try {
      await navigator.clipboard.writeText(newKey.key)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      toast({ title: 'Select the key and copy it by hand', variant: 'destructive' })
    }
  }

  const keys = keysQuery.data ?? []

  return (
    <>
      <PageHeader>TOD API keys</PageHeader>
      <p className="mt-2 text-text-secondary">Keys that let a program or script use TOD. Give each program its own.</p>
      <Button className="mt-5" onClick={() => setShowCreateDialog(true)}>Create TOD API key</Button>
      {revokeMutation.isError && <p role="alert" className="mt-5 text-error">{getErrorMessage(revokeMutation.error, 'The key was not revoked.')}</p>}
      {!keysQuery.data ? (
        keysQuery.isError ? (
          <p role="alert" className="mt-6">
            {getErrorMessage(keysQuery.error, 'The keys did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void keysQuery.refetch()}>Try again</Button>
          </p>
        ) : <p role="status" className="mt-6 text-text-secondary">Loading keys…</p>
      ) : !keys.length ? <p className="mt-6 text-text-secondary">No TOD API keys yet.</p> : (
        <ul className="mt-6 divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel text-sm">
          {keys.map(key => {
            const [words, color] = stateOf(key)
            return (
              <li key={key.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3.5">
                <div className="min-w-0 flex-1 basis-64 [overflow-wrap:anywhere]">
                  <p><span className="font-medium">{key.name}</span> <code className="ml-2 text-xs text-text-muted">{key.key_prefix}…</code></p>
                  <p className="mt-0.5 text-text-secondary">{key.scopes.map(s => AVAILABLE_SCOPES.find(a => a.id === s)?.label ?? s).join(', ')}</p>
                  <p className="mt-0.5 text-text-muted">
                    {key.last_used_at ? <>Used <time title={formatDateTime(key.last_used_at)}>{relativeTime(key.last_used_at)}</time></> : 'Never used'}
                    {key.expires_at ? `, expires ${formatDate(key.expires_at)}` : ', never expires'}
                  </p>
                </div>
                <span className={color}>{words}</span>
                {!key.revoked_at && (
                  <Button size="sm" variant="ghost" aria-label={'Revoke ' + key.name} disabled={revokeMutation.isPending} onClick={async () => {
                    if (await confirmAction('Revoke this TOD API key? Whatever uses it stops working at once. This can’t be undone.', key.name)) revokeMutation.mutate(key.id)
                  }}>Revoke</Button>
                )}
              </li>
            )
          })}
        </ul>
      )}

      {/* Create TOD API key dialog */}
      <Dialog open={showCreateDialog} onOpenChange={open => { setShowCreateDialog(open); if (!open) { resetForm(); createMutation.reset() } }}>
        <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Create TOD API key</DialogTitle>
            <DialogDescription>
              Choose only the scopes needed for this organization. Write access does not include
              read access. Use a separate key and expiry date for each program.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-2">
            {/* Name */}
            <div>
              <label htmlFor="api-key-name" className="text-sm font-medium text-text-secondary block mb-1.5">
                Key name
              </label>
              <Input id="api-key-name"
                placeholder="e.g. Reporting script"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>

            {/* Scopes */}
            <div>
              <p className="text-sm font-medium text-text-secondary block mb-2">Permissions</p>
              <label className="flex items-center gap-2 py-2 text-sm">
                <input
                  type="checkbox"
                  checked={msp}
                  onChange={(e) => {
                    setMsp(e.target.checked)
                    setSelectedScopes([])
                    setSite('')
                  }}
                />
                Grant MSP evidence access to one site
              </label>
              {msp ? (
                <>
                  <NativeSelect
                    aria-label="MSP site"
                    className="w-full"
                    value={site}
                    onChange={(e) => setSite(e.target.value)}
                  >
                    <option value="">Choose a site</option>
                    {sites.data?.sites.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </NativeSelect>
                  <p className="mt-2 text-sm text-text-secondary">
                    {sites.isError
                      ? 'Sites unavailable.'
                      : sites.data?.sites.length === 0
                        ? 'Create a site and assign devices first.'
                        : 'Read-only access to recent events for devices assigned to this site, including future assignments. Excludes notes and raw configurations.'}
                  </p>
                </>
              ) : (
                <div className="grid gap-x-6 sm:grid-cols-2">
                  {AVAILABLE_SCOPES.map((scope) => (
                    <label
                      key={scope.id}
                      className="flex cursor-pointer items-center gap-3 py-1.5"
                    >
                      <Checkbox
                        checked={selectedScopes.includes(scope.id)}
                        onCheckedChange={() => toggleScope(scope.id)}
                      />
                      <span className="text-sm">{scope.label}</span>
                    </label>
                  ))}
                </div>
              )}
            </div>
            {createMutation.isError && (
              <p role="alert" className="text-sm text-error">{getErrorMessage(createMutation.error, 'Could not create key. Check permissions, site and expiry.')}</p>
            )}

            {/* Expiry */}
            <div>
              <label htmlFor="api-key-expiry" className="text-sm font-medium text-text-secondary block mb-1.5">
                Expiry date{' '}
                <span className="text-text-muted font-normal">
                  {msp ? '(required, midnight UTC)' : '(optional, midnight UTC)'}
                </span>
              </label>
              <Input id="api-key-expiry"
                type="date"
                value={expiresAt}
                onChange={(e) => setExpiresAt(e.target.value)}
                min={today}
              />
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => { setShowCreateDialog(false); resetForm(); createMutation.reset() }}>
              Cancel
            </Button>
            <Button
              onClick={handleCreate}
              disabled={!name.trim() || !canCreate || createMutation.isPending}
            >
              {createMutation.isPending ? 'Creating...' : 'Create Key'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* The key is shown once, so only its own button closes this. */}
      <Dialog open={!!newKey}>
        <DialogContent className="max-w-lg [&>button:last-child]:hidden" onEscapeKeyDown={e => e.preventDefault()} onInteractOutside={e => e.preventDefault()}>
          <DialogHeader>
            <DialogTitle>TOD API key created</DialogTitle>
            <DialogDescription>Copy it now and keep it somewhere safe. TOD can’t show it again.</DialogDescription>
          </DialogHeader>
          <pre className="whitespace-pre-wrap break-all rounded-inset bg-elevated/60 p-4 font-mono text-sm">{newKey?.key}</pre>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => void copyKey()}>{copied ? 'Copied' : 'Copy'}</Button>
            <Button onClick={() => { setNewKey(null); setCopied(false) }}>I have saved it</Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
