import { confirmAction } from '@/components/ui/confirm-action'
import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog'

type Choice = {
  id: string
  name: string
  resource: string
  state: string
  guest: boolean
  linked: boolean
  alerts: boolean
  selected: boolean
}
type Preview = { name: string; resource_id: string; source_state: string }
const SHOWN = 50
const input = 'mt-1 block w-full rounded-[var(--radius-control)] border border-border-default bg-panel p-2'

export function ProxmoxSetup({
  base,
  cluster,
  replace,
  label,
}: {
  base: string
  replace?: string
  cluster?: string
  label?: string
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [name, setName] = useState(label || '')
  const [origin, setOrigin] = useState('')
  const [token, setToken] = useState('')
  const [pem, setPem] = useState('')
  const [preview, setPreview] = useState<Preview[]>()
  const [id, setId] = useState(cluster)
  const [choices, setChoices] = useState<Choice[]>()
  const [added, setAdded] = useState<number>()
  const [term, setTerm] = useState('')
  const found = choices?.filter((d) => (d.name + ' ' + d.resource).toLowerCase().includes(term.trim().toLowerCase())) ?? []
  const cache = useQueryClient()
  const url = base + '/integrations/proxmox'
  function close() {
    if (busy) return
    setOpen(false)
    setToken('')
    setPem('')
    setOrigin('')
    setName(label || '')
    setPreview(undefined)
    setId(cluster)
    setChoices(undefined)
    setAdded(undefined)
    setError('')
    setTerm('')
  }
  async function run(task: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await task()
    } catch (e) {
      setError(getErrorMessage(e, 'Unable to complete setup. Check access and try again.'))
    } finally {
      setBusy(false)
    }
  }
  async function load(key: string) {
    const { data } = await api.post<Choice[]>(url + '/' + key + '/fleet', null)
    setChoices(data.map((d) => ({ ...d, selected: d.linked })))
  }
  async function connect() {
    const { data } = await api.post<{ id?: string; resources?: Preview[] }>(url + '/setup', {
      label: name.trim(),
      origin: origin.trim(),
      token: token.trim(),
      ca_pem: pem.trim(),
      save: !!preview,
      replace_id: replace,
    })
    if (!data.id) {
      setPreview(data.resources)
      return
    }
    setToken('')
    setPem('')
    setId(data.id)
    setPreview(undefined)
    void cache.invalidateQueries({ queryKey: ['integration-health'] })
    void cache.invalidateQueries({ queryKey: ['integration-preview'] })
    await load(data.id)
  }
  async function save() {
    const selected = choices!.filter((d) => d.selected)
    const { data } = await api.post(url + '/' + id + '/fleet', {
      selected: selected.map((d) => d.id),
      alerts: selected.filter((d) => d.alerts).map((d) => d.id),
    })
    setAdded(data.added)
    void cache.invalidateQueries()
  }
  function toggle(row: Choice, key: 'alerts' | 'selected') {
    setChoices((old) => old?.map((d) => (d.id === row.id ? { ...d, [key]: !d[key] } : d)))
  }
  return (
    <>
      <Button
        size={cluster || replace ? "sm" : "default"}
        variant="secondary"
        onClick={() => {
          setOpen(true)
          if (cluster) void run(() => load(cluster))
        }}
      >
        {cluster ? 'Manage fleet' : replace ? 'Connection settings' : 'Connect Proxmox VE'}
      </Button>
      <Dialog
        open={open}
        onOpenChange={(value) => {
          if (!value) close()
        }}
      >
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{label || name || 'Connect Proxmox VE'}</DialogTitle>
            <DialogDescription>
              {id
                ? 'Choose fleet entries and guest alerts. Storage stays in the cluster view.'
                : replace
                  ? 'Enter the original HTTPS origin, a new token and any required public CA to replace the connection details.'
                  : 'Use a read-only Proxmox VE API token. Test access before saving.'}
            </DialogDescription>
          </DialogHeader>
          {error && (
            <p role="alert" className="text-error">
              {error}
            </p>
          )}
          {added !== undefined ? (
            <>
              <p role="status">Fleet saved. Added {added} devices and updated alert preferences.</p>
              <Button onClick={close}>Done</Button>
            </>
          ) : choices ? (
            <>
              <p className="text-sm">
                Existing entries stay enrolled. Enable an alert only for guests that should always
                run.
              </p>
              {choices.length > 10 && (
                <Input type="search" aria-label="Find a node or guest" placeholder="Name or ID" value={term} onChange={(e) => setTerm(e.target.value)} />
              )}
              <div className="divide-y divide-border-subtle">
                {found.slice(0, SHOWN).map((d) => (
                  <div
                    key={d.id}
                    className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm"
                  >
                    <label className="break-all">
                      <input
                        type="checkbox"
                        disabled={busy || d.linked}
                        checked={d.selected}
                        onChange={() => toggle(d, 'selected')}
                      />{' '}
                      {d.name} · {d.resource} · {d.state}
                    </label>
                    {d.guest && (
                      <label>
                        <input
                          aria-label={'Alert if ' + d.name + ' stops'}
                          type="checkbox"
                          disabled={busy || !d.selected}
                          checked={d.selected && d.alerts}
                          onChange={() => toggle(d, 'alerts')}
                        />{' '}
                        Alert if stopped
                      </label>
                    )}
                  </div>
                ))}
              </div>
              {!choices.length ? <p>No visible nodes or guests.</p> : !found.length && <p>No node or guest matches.</p>}
              {found.length > SHOWN && <p className="text-sm text-text-muted">Showing {SHOWN} of {found.length}. Type part of a name to find the others.</p>}
              <Button disabled={busy || !choices.some((d) => d.selected)} onClick={() => run(save)}>
                Save fleet
              </Button>
            </>
          ) : id ? (
            <Button disabled={busy} onClick={() => run(() => load(id))}>
              {busy ? 'Reading inventory…' : 'Retry inventory'}
            </Button>
          ) : !window.isSecureContext ? (
            <p>Open TOD over HTTPS or localhost to enter a token.</p>
          ) : preview ? (
            <>
              <p>
                {origin} · {preview.length} resources visible
              </p>
              <ul className="max-h-64 overflow-y-auto text-sm">
                {preview.map((d) => (
                  <li key={d.resource_id}>
                    {d.name} · {d.resource_id} · {d.source_state}
                  </li>
                ))}
              </ul>
              <div className="flex justify-end gap-2">
                <Button variant="secondary" disabled={busy} onClick={() => setPreview(undefined)}>
                  Back
                </Button>
                <Button disabled={busy} onClick={() => run(connect)}>
                  Connect and choose devices
                </Button>
              </div>
            </>
          ) : (
            <fieldset disabled={busy} className="space-y-4 text-sm">
              <label className="block">
                Cluster name
                <input
                  className={input}
                  value={name}
                  maxLength={100}
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
              <label className="block">
                HTTPS origin
                <input
                  className={input}
                  value={origin}
                  placeholder="https://pve.example.org:8006"
                  onChange={(e) => setOrigin(e.target.value)}
                />
              </label>
              <label className="block">
                API token
                <input
                  className={input}
                  type="password"
                  autoComplete="new-password"
                  placeholder="USER@REALM!TOKENID=VALUE"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                />
              </label>
              <label className="block">
                Public CA certificate (optional PEM)
                <textarea
                  className={input}
                  rows={3}
                  value={pem}
                  onChange={(e) => setPem(e.target.value)}
                />
              </label>
              <Button
                disabled={!name.trim() || !origin.trim() || !token.trim()}
                onClick={() => run(connect)}
              >
                {busy ? 'Testing…' : 'Test connection'}
              </Button>
              {replace && (
                <Button
                  variant="secondary"
                  type="button"
                  onClick={async () => {
                    if (
                      await confirmAction(
                        'Disconnect this cluster from TOD? Revoke the token separately in Proxmox.',
                        label,
                      )
                    )
                      void run(async () => {
                        await api.delete(url + '/' + replace)
                        setOpen(false)
                        setToken('')
                        void cache.invalidateQueries()
                      })
                  }}
                >
                  Disconnect
                </Button>
              )}
            </fieldset>
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}
