import { confirmAction } from '@/components/ui/confirm-action'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

interface TerminalInfo {
  host: string | null
  address: string
  port: number
  loopback: boolean
  keys: { id: string; name: string; fingerprint: string }[]
}

export function TerminalKeys() {
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const tenant = user?.role === 'super_admin' ? selected : user?.tenant_id
  return (
    <details className="px-6 py-3.5 [overflow-wrap:anywhere]">
      <summary className="cursor-pointer font-medium">
        Terminal access
      </summary>
      {tenant && user ? (
        <KeyList key={tenant} tenant={tenant} owner={user.id} />
      ) : (
        <p className="mt-2 text-sm">Select an organization in the header to manage your SSH keys.</p>
      )}
    </details>
  )
}

function KeyList({ tenant, owner }: { tenant: string; owner: string }) {
  const cache = useQueryClient()
  const queryKey = ['terminal-keys', tenant, owner]
  const url = `/api/tenants/${tenant}/terminal-keys`
  const [name, setName] = useState('')
  const [key, setKey] = useState('')
  const { data, isError } = useQuery({
    queryKey,
    queryFn: async () => (await api.get<TerminalInfo>(url)).data,
  })
  const save = useMutation({
    mutationFn: async (id: string | null) => {
      if (id) await api.delete(`${url}/${id}`)
      else await api.post(url, { name: name.trim(), public_key: key.trim() })
    },
    onSuccess: (_, id) => {
      if (!id) {
        setName('')
        setKey('')
      }
      toast.success(id ? 'Key revoked' : 'SSH key added')
      void cache.invalidateQueries({ queryKey })
    },
    onError: (err: { response?: { status?: number } }) =>
      toast.error(
        err.response?.status === 409
          ? 'Key already registered or ten-key limit reached.'
          : 'Unable to update keys. Check the public key and gateway.',
      ),
  })
  if (!data) return <p role="status">{isError ? 'Could not load terminal access.' : 'Loading…'}</p>
  const host = data.address === '0.0.0.0' ? window.location.hostname : data.address
  const command = `ssh -p ${data.port} tod@${host}`
  return (
    <div className="mt-3 max-w-xl space-y-4">
      {data.host ? (
        <>
          <p>
            Register your SSH public key for this organization. Use a different key for each
            organization.
          </p>
          <form
            className="space-y-2"
            onSubmit={(e) => {
              e.preventDefault()
              if (
                !/^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/]+=*( [^\r\n]*)?$/.test(
                  key.trim(),
                ) ||
                /PRIVATE KEY/.test(key)
              ) {
                setKey('')
                toast.error('Paste one OpenSSH public key from a .pub file.')
                return
              }
              save.mutate(null)
            }}
          >
            <Input
              aria-label="Key name"
              placeholder="Key name (e.g. laptop)"
              maxLength={64}
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <textarea
              aria-label="SSH public key"
              className="w-full rounded-inset border border-border bg-background p-3 font-mono text-xs"
              placeholder="ssh-ed25519 …  Public key only"
              required
              maxLength={8192}
              autoComplete="off"
              spellCheck={false}
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
            <Button type="submit" disabled={save.isPending || !name.trim() || !key.trim()}>
              Add SSH key
            </Button>
          </form>
          {data.loopback && <p>Local access only. Run on the TOD host or use an SSH jump host.</p>}
          <div className="flex items-center gap-2">
            <code className="break-all">{command}</code>
            <Button
              variant="secondary"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(command)
                  toast.success('Command copied')
                } catch {
                  toast.error('Select and copy the command manually.')
                }
              }}
            >
              Copy
            </Button>
          </div>
          <p className="break-all text-xs text-text-muted">
            Verify the server fingerprint on first login
            <br />
            {data.host}
          </p>
        </>
      ) : (
        <p>Terminal gateway unavailable.</p>
      )}
      {data.keys.map((k) => (
        <div key={k.id} className="flex items-center justify-between gap-2 border-t border-border pt-2">
          <div className="break-all">
            {k.name}
            <div className="font-mono text-xs text-text-muted">{k.fingerprint}</div>
          </div>
          <Button
            variant="secondary"
            disabled={save.isPending}
            onClick={async () => {
              if (await confirmAction(`Revoke SSH access for ${k.name}?`)) save.mutate(k.id)
            }}
          >
            Revoke
          </Button>
        </div>
      ))}
    </div>
  )
}
