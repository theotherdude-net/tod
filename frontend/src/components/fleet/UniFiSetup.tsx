import { NativeSelect } from '@/components/ui/native-select'
import { useState } from 'react'
import { api } from '@/lib/api'
import { Button } from '@/components/ui/button'

type Site = { id: string; name: string }

type Existing = { id: string; label: string; local?: boolean }

export function UniFiSetup({
  base,
  done,
  existing,
  cancel,
}: {
  cancel?: () => void
  base: string
  existing?: Existing
  done: (id: string) => void
}) {
  const [open, setOpen] = useState(!!cancel)
  const [local, setLocal] = useState(existing?.local ?? false)
  const [address, setAddress] = useState('')
  const [hostname, setHostname] = useState('')
  const [certificate, setCertificate] = useState<File>()
  const [linked, setLinked] = useState<string[]>([])
  const [consoleId, setConsoleId] = useState('')
  const [key, setKey] = useState('')
  const [sites, setSites] = useState<Site[]>([])
  const [site, setSite] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  function reset() {
    setLocal(existing?.local ?? false)
    setAddress('')
    setHostname('')
    setCertificate(undefined)
    setLinked([])
    setKey('')
    setConsoleId('')
    setSites([])
    setSite('')
    setError('')
    setOpen(false)
  }
  async function submit() {
    setBusy(true)
    setError('')
    try {
      if (local && certificate && certificate.size > 65536) {
        setError('Choose a public PEM certificate up to 64 KB.')
        return
      }
      const pem = local && certificate ? await certificate.text() : ''
      if (
        local &&
        certificate &&
        !/^(?:-----BEGIN CERTIFICATE-----[a-zA-Z0-9+/=\s]+-----END CERTIFICATE-----\s*)+$/.test(
          pem.trim(),
        )
      ) {
        setError('Choose a public certificate in PEM format. Never upload a private key.')
        return
      }
      const { data } = await api.post<{
        sites?: Site[]
        id?: string
        linked?: string[]
      }>(
        base + '/unifi/setup',
        {
          ...(local
            ? {
                local_ip: address.trim(),
                tls_name: hostname.trim() || null,
                ca_pem: pem,
              }
            : { console_id: consoleId.trim() }),
          replace_id: existing?.id,
          api_key: key.trim(),
          site_id: site || null,
        },
        { timeout: 60000 },
      )
      if (data.id) {
        reset()
        done(data.id)
      } else if (data.sites?.length) {
        setLinked(data.linked ?? [])
        setSites(data.sites)
        setSite(data.sites.length === 1 ? data.sites[0].id : '')
      } else setError('No sites are visible to this key.')
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
      setError(
        typeof detail === 'string'
          ? detail
          : local
            ? 'Check the LAN IP, certificate name, public certificate and local Network key.'
            : 'Check the console ID and Site Manager key and try again.',
      )
    } finally {
      setBusy(false)
    }
  }
  if (!open)
    return (
      <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
        {existing ? 'Change connection' : 'Connect UniFi'}
      </Button>
    )
  const field = 'mt-1 w-full rounded-[var(--radius-control)] border border-border-default bg-panel p-2'
  return (
    <form
      className="space-y-3 text-sm"
      onSubmit={(e) => {
        e.preventDefault()
        if (!busy) void submit()
      }}
    >
      {!cancel && <h3 className="font-medium">
        {existing ? 'Change connection for ' + existing.label : 'Connect UniFi'}
      </h3>}
      {!sites.length && (
        <fieldset className="flex gap-4 flex-wrap" disabled={busy}>
          <legend className="mb-1">Connection</legend>
          {[false, true].map((direct) => (
            <label key={String(direct)} className="flex gap-2 items-center">
              <input
                type="radio"
                name="unifi-connection"
                checked={local === direct}
                onChange={() => {
                  setLocal(direct)
                  setKey('')
                  setCertificate(undefined)
                  setError('')
                }}
              />
              {direct ? 'Local Network' : 'Site Manager'}
            </label>
          ))}
        </fieldset>
      )}
      <p className="text-text-secondary">
        {local
          ? 'TOD connects directly over HTTPS. Create a dedicated read-only key in UniFi Network → Integrations.'
          : 'Use a dedicated read-only Site Manager key. TOD contacts api.ui.com.'}{' '}
        Keys are encrypted when saved.
      </p>
      {window.isSecureContext === false ? (
        <p className="text-warning">
          Open TOD over HTTPS or a localhost tunnel before entering a key.
        </p>
      ) : (
        <>
          {!sites.length ? (
            <>
              {local ? (
                <>
                  <label className="block">
                    Controller LAN IPv4 address
                    <input
                      className={field}
                      required
                      disabled={busy}
                      placeholder="192.168.1.1"
                      value={address}
                      onChange={(e) => setAddress(e.target.value)}
                    />
                  </label>
                  <label className="block">
                    Certificate hostname (if different from IP)
                    <input
                      className={field}
                      disabled={busy}
                      placeholder="console.example.net"
                      value={hostname}
                      onChange={(e) => setHostname(e.target.value)}
                    />
                  </label>
                  <label className="block">
                    Public certificate or CA for private TLS (PEM)
                    <input
                      type="file"
                      accept=".pem,.crt"
                      className={field}
                      disabled={busy}
                      onChange={(e) => setCertificate(e.target.files?.[0])}
                    />
                  </label>
                  <p className="text-xs text-text-secondary">
                    For a self-signed certificate, verify its fingerprint first. Leave the file
                    empty for a publicly trusted certificate.
                  </p>
                </>
              ) : (
                <>
                  <label className="block">
                    Console ID
                    <input
                      className={field}
                      required
                      value={consoleId}
                      disabled={busy}
                      onChange={(e) => setConsoleId(e.target.value)}
                    />
                  </label>
                  <p className="text-xs text-text-muted">
                    Copy the ID after /consoles/ in the console’s Site Manager URL.
                  </p>
                </>
              )}
              <label className="block">
                {local ? 'Local Network API key' : 'Site Manager API key'}
                <input
                  className={field}
                  type="password"
                  autoComplete="new-password"
                  required
                  value={key}
                  disabled={busy}
                  onChange={(e) => setKey(e.target.value)}
                />
              </label>
            </>
          ) : (
            <>
              <label className="block">
                Site to monitor
                <NativeSelect
                  className={field}
                  required
                  value={site}
                  disabled={busy}
                  onChange={(e) => setSite(e.target.value)}
                >
                  <option value="">Choose a site</option>
                  {sites.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} · {s.id.slice(0, 8)}
                    </option>
                  ))}
                </NativeSelect>
              </label>
              {existing ? (
                <div role="status">
                  <p>
                    {linked.length} linked devices matched. History and SNMP settings stay in place.
                    Saving replaces the current key.
                  </p>
                  <p className="break-words">
                    {linked.slice(0, 5).join(', ')}
                    {linked.length > 5 ? '…' : ''}
                  </p>
                </div>
              ) : (
                <p>
                  Next, choose devices to monitor. Open SNMP interfaces for optional per-port
                  graphs.
                </p>
              )}
            </>
          )}
          <Button size="sm" disabled={busy} type="submit">
            {busy
              ? 'Connecting…'
              : sites.length
                ? existing
                  ? 'Save connection'
                  : 'Connect site'
                : 'Test and list sites'}
          </Button>
        </>
      )}
      <Button
        className="ml-2"
        type="button"
        variant="ghost"
        size="sm"
        disabled={busy}
        onClick={cancel ?? reset}
      >
        Cancel
      </Button>
      {error && (
        <p role="alert" className="text-error">
          {error}
        </p>
      )}
    </form>
  )
}
