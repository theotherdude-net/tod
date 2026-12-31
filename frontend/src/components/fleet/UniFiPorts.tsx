import { NativeSelect } from '@/components/ui/native-select'
import { confirmAction } from '@/components/ui/confirm-action'
import { InterfacePicker, type Selection } from './InterfacePicker'
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { Button } from '@/components/ui/button'

type Router = {
  source_id: string
  name: string
  enabled: boolean
  ip_address?: string
  id?: string
  count?: number
}

export function UniFiPorts({
  base,
  managed,
  finish,
}: {
  base: string
  managed: boolean
  finish: () => void
}) {
  const cache = useQueryClient()
  const url = base + '/ports'
  const options = useQuery({
    queryKey: ['unifi-ports', url],
    queryFn: async () => (await api.get<Router[]>(url, { timeout: 60000 })).data,
    retry: false,
    staleTime: 0,
  })
  const [source, setSource] = useState('')
  const [selection, setSelection] = useState<Selection | null>(null)
  const [address, setAddress] = useState('')
  const [revision, refresh] = useState(0)
  const [community, setCommunity] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const devices = options.data ?? []
  const router = devices.find((d) => d.source_id === source) ?? devices[0]
  const field = 'mt-1 w-full rounded border border-border bg-panel p-2'
  async function save(edit = false) {
    if (!router || busy || !managed || (!router.enabled && !Object.keys(selection ?? {}).length))
      return
    if (
      router.enabled &&
      !edit &&
      !await confirmAction(
        'Stop SNMP and remove its community? UniFi monitoring and history will stay in place.',
      )
    )
      return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      if (edit)
        await api.put(url + '/' + router.source_id, { interfaces: selection }, { timeout: 60000 })
      else if (router.enabled) await api.delete(url + '/' + router.source_id)
      else
        await api.post(
          url,
          {
            source_id: router.source_id,
            address: address.trim(),
            community,
            interfaces: selection,
          },
          { timeout: 90000 },
        )
      setCommunity('')
      setSelection(null)
      setAddress('')
      setNotice(
        router.enabled && !edit
          ? 'SNMP disabled. UniFi monitoring continues.'
          : 'Saved. Allow a few minutes for the poller to load the SNMP collection template and collect two readings. Open the device in Devices and choose Traffic.',
      )
      await options.refetch()
      void cache.invalidateQueries({ queryKey: ['devices'] })
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
      setError(
        typeof detail === 'string' ? detail : 'Check the LAN address and community, then retry.',
      )
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="space-y-3 rounded-lg border border-border p-4 text-sm">
      <h3 className="font-medium">Optional SNMP interface graphs</h3>
      <p className="text-text-secondary">
        UniFi supplies health and uplink traffic. SNMP adds receive and transmit graphs for selected
        interfaces.
      </p>
      {options.isError ? (
        <p role="alert">
          Could not load devices.{' '}
          <button className="text-accent underline" onClick={() => void options.refetch()}>
            Retry
          </button>
        </p>
      ) : options.isPending ? (
        <p>Checking devices…</p>
      ) : !router ? (
        <p>
          {managed
            ? 'No devices were reported by this site.'
            : 'This site uses a server file. Configure supplemental ports on the server.'}
        </p>
      ) : (
        <>
          <label className="block">
            Device
            <NativeSelect
              className={field}
              value={router.source_id}
              disabled={busy}
              onChange={(e) => {
                setSource(e.target.value)
                setAddress('')
                setCommunity('')
                setSelection(null)
                setNotice('')
                setError('')
              }}
            >
              {devices.map((d) => (
                <option key={d.source_id} value={d.source_id}>
                  {d.name} · {d.source_id.slice(0, 8)}
                </option>
              ))}
            </NativeSelect>
          </label>
          {router.enabled && (
            <p>
              SNMP configured · {router.ip_address} · {router.count} interfaces
            </p>
          )}
          {router.enabled && (
            <InterfacePicker
              readOnly={!managed}
              key={router.source_id}
              url={url + '/' + router.source_id + '/inspect'}
              body={{}}
              disabled={busy}
              onChange={managed ? setSelection : () => {}}
            />
          )}
          {managed && router.enabled && selection && (
            <Button
              size="sm"
              disabled={busy || !Object.keys(selection).length}
              onClick={() => void save(true)}
            >
              Save interfaces
            </Button>
          )}
          {router.id && (
            <a
              className="block text-accent underline"
              href={
                base.split('/integrations')[0].replace('/api/', '/') +
                '/devices/' +
                router.id +
                '?view=traffic'
              }
            >
              Open traffic graphs
            </a>
          )}
          {!managed ? (
            <p>Managed on the server. This wizard leaves the existing configuration intact.</p>
          ) : router.enabled ? (
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => void save()}>
              Disable SNMP
            </Button>
          ) : window.isSecureContext === false ? (
            <p>Open TOD over HTTPS or a localhost tunnel to enter a community.</p>
          ) : (
            <form
              className="space-y-3"
              onSubmit={(e) => {
                e.preventDefault()
                void save()
              }}
            >
              <p>
                Enable read-only SNMP v2c on the device. Use a trusted management network because
                v2c sends the community in clear text. The poller needs access to UDP 161.
              </p>
              <label className="block">
                Device LAN address
                <input
                  required
                  className={field}
                  disabled={busy}
                  placeholder={router.ip_address ?? '192.168.1.1'}
                  value={address}
                  onChange={(e) => {
                    setAddress(e.target.value)
                    setSelection(null)
                  }}
                />
              </label>
              <label className="block">
                Read-only community
                <input
                  required
                  maxLength={255}
                  className={field}
                  disabled={busy}
                  type="password"
                  autoComplete="new-password"
                  value={community}
                  onChange={(e) => {
                    refresh((v) => v + 1)
                    setCommunity(e.target.value)
                    setSelection(null)
                  }}
                />
              </label>
              <p>
                {router.id
                  ? 'Reuses the linked device.'
                  : 'Creates one linked device and its SNMP collection template. Existing devices will not be overwritten.'}{' '}
                TOD encrypts the community at rest.
              </p>
              {address.trim() && community && (
                <InterfacePicker
                  key={router.source_id + address + ':' + revision}
                  url={url + '/discover'}
                  body={{
                    source_id: router.source_id,
                    address: address.trim(),
                    community,
                  }}
                  onChange={setSelection}
                  disabled={busy}
                />
              )}
              <Button
                size="sm"
                disabled={busy || !Object.keys(selection ?? {}).length}
                type="submit"
              >
                {busy ? 'Saving…' : 'Enable SNMP'}
              </Button>
            </form>
          )}
        </>
      )}
      {notice && <p role="status">{notice}</p>}
      {error && (
        <p role="alert" className="text-error">
          {error}
        </p>
      )}
      <Button disabled={busy} size="sm" variant="secondary" onClick={finish}>
        Return to inventory
      </Button>
    </section>
  )
}
