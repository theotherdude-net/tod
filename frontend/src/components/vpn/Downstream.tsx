import { NativeSelect } from '@/components/ui/native-select'
import { confirmAction } from '@/components/ui/confirm-action'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, credentialProfilesApi, type VpnPeerResponse } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { getErrorMessage } from '@/lib/errors'

const labels = {
  ping: 'Ping · ICMP',
  snmp: 'SNMP v2c / v3 · UDP 161',
  ssh: 'SSH / SFTP · TCP 22',
  routeros: 'RouterOS API over TLS · TCP 8729',
  winbox: 'WinBox · TCP 8291',
}
type Service = keyof typeof labels
const defaults: Service[] = ['ping', 'snmp']
function Services({
  value,
  change,
  disabled,
}: {
  value: Service[]
  change: (next: Service[]) => void
  disabled: boolean
}) {
  return (
    <fieldset disabled={disabled} className="my-3 flex flex-wrap gap-3">
      <legend className="mb-2 font-medium">Services through the tunnel</legend>
      {(Object.keys(labels) as Service[]).map((key) => (
        <label key={key} className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={value.includes(key)}
            onChange={(e) =>
              change(e.target.checked ? [...value, key] : value.filter((k) => k !== key))
            }
          />
          {labels[key]}
        </label>
      ))}
    </fieldset>
  )
}

type Host = { name: string; address: string }
type Target = Host & {
  id: string
  alias: string
  device_id: string | null
  services: Service[]
  managed: boolean
  source: string
  apply: string[]
  remove: string[]
}
type Source = {
  devices: { id: number; name: string; ip: string }[]
  maps: { name: string; nodes: { ref: number; submap: boolean }[] }[]
}
type Result = {
  checks?: Record<string, string>
  can_enroll?: boolean
  sys_name?: string
  sys_object_id?: string
  error?: string
  ping?: boolean
  device_id?: string
}

export function Downstream({ tenant, peers }: { tenant: string; peers: VpnPeerResponse[] }) {
  const [peer, setPeer] = useState('')
  return (
    <details className="rounded-lg border border-border bg-panel px-6 py-3.5 text-sm">
      <summary className="cursor-pointer font-medium">Downstream monitoring</summary>
      <p className="my-3 text-text-secondary">
        Choose a gateway to monitor private devices over WireGuard. Each target uses one VPN
        address. The gateway’s site and alert dependency are applied on enrollment.
      </p>
      <NativeSelect
        aria-label="Monitoring gateway"
        value={peer}
        onChange={(e) => setPeer(e.target.value)}
      >
        <option value="">Choose a gateway</option>
        {peers.map((p) => (
          <option key={p.id} value={p.id} disabled={!p.is_enabled}>
            {p.device_hostname} · {p.assigned_ip}
          </option>
        ))}
      </NativeSelect>
      {peers.some((p) => p.id === peer) && <Targets key={peer} tenant={tenant} peer={peer} />}
    </details>
  )
}

export function Targets({ tenant, peer }: { tenant: string; peer: string }) {
  const url = '/api/tenants/' + tenant + '/vpn/peers/' + peer + '/targets'
  const targets = useQuery({
    queryKey: ['vpn-targets', tenant, peer],
    queryFn: async () => (await api.get<Target[]>(url)).data,
  })
  const source = useQuery({
    queryKey: ['dude', tenant],
    queryFn: async () => (await api.get<Source | null>('/api/tenants/' + tenant + '/dude')).data,
  })
  const [services, setServices] = useState<Service[]>([])
  const profiles = useQuery({
    queryKey: ['vpn-profiles', tenant],
    queryFn: () => credentialProfilesApi.list(tenant),
  })
  const [host, setHost] = useState<Host>({ name: '', address: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function reserve() {
    setError('')
    setBusy(true)
    try {
      await api.post(url, { ...host, services })
      await targets.refetch()
      setHost({ name: '', address: '' })
      setServices([])
    } catch (err) {
      setError(getErrorMessage(err, 'The address was not reserved.'))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="space-y-3 mt-4">
      {source.data && (
        <NativeSelect
          value=""
          aria-label="Choose imported device"
          className="max-w-full"
          onChange={(e) => {
            const d = source.data?.devices.find((d) => String(d.id) === e.target.value)
            if (d) setHost({ name: d.name, address: d.ip })
          }}
        >
          <option value="">Use a saved Dude device…</option>
          {source.data.devices.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name} · {d.ip} ·{' '}
              {source.data?.maps
                .filter((m) => m.nodes.some((n) => !n.submap && n.ref === d.id))
                .map((m) => m.name)
                .join(', ')}
            </option>
          ))}
        </NativeSelect>
      )}
      <Services value={services} change={setServices} disabled={busy} />
      <div className="flex flex-wrap gap-2">
        <Input
          className="max-w-56"
          placeholder="Device name"
          aria-label="Device name"
          value={host.name}
          onChange={(e) => setHost({ ...host, name: e.target.value })}
        />
        <Input
          className="max-w-56"
          placeholder="Private IPv4 address"
          aria-label="Private IPv4 address"
          value={host.address}
          onChange={(e) => setHost({ ...host, address: e.target.value })}
        />
        <Button
          type="button"
          disabled={busy || !services.length || !host.name.trim() || !host.address}
          onClick={reserve}
        >
          Reserve address
        </Button>
      </div>
      <p className="text-text-muted">
        Reservation updates the tunnel. Expand the target to review forwarding and test services.
        Management access is optional.
      </p>
      {targets.isError && (
        <p role="alert">
          {getErrorMessage(targets.error, 'The targets did not load.')}{' '}
          <Button type="button" size="sm" variant="secondary" onClick={() => void targets.refetch()}>Try again</Button>
        </p>
      )}
      {error && <p role="alert" className="text-error">{error}</p>}
      {targets.data?.map((t) => (
        <Monitor
          profiles={profiles.data ?? []}
          key={t.id}
          target={t}
          url={url + '/' + t.id}
          refresh={() => targets.refetch()}
        />
      ))}
    </div>
  )
}

function Monitor({
  target: t,
  url,
  refresh,
  profiles,
}: {
  target: Target
  url: string
  refresh: () => Promise<unknown>
  profiles: { id: string; name: string; credential_type: string }[]
}) {
  const [services, setServices] = useState(t.services ?? defaults)
  const [preview, setPreview] = useState<string[]>()
  const [community, setCommunity] = useState('')
  const [profile, setProfile] = useState('')
  const [native, setNative] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [result, setResult] = useState<Result>()
  const dirty = services.join() !== (t.services ?? defaults).join()
  const snmp = services.includes('snmp')
  const router = services.includes('routeros')
  const [confirm, setConfirm] = useState(false)
  const [manualRemoved, setManualRemoved] = useState(false)
  function reset() {
    setMessage('')
    setResult(undefined)
    setConfirm(false)
  }
  async function act(
    action: 'preview' | 'apply' | 'manual' | 'remove' | 'test' | 'enroll' | 'release',
  ) {
    reset()
    setBusy(true)
    try {
      if (action === 'preview') {
        setPreview((await api.post<Target>(url + '/preview', { services })).data.apply)
      } else if (action === 'release') {
        await api.delete(url)
        await refresh()
      } else if (action === 'test' || action === 'enroll') {
        const { data } = await api.post<Result>(url + '/probe', {
          ...(snmp && (profile ? { profile_id: profile } : community ? { community } : {})),
          ...(router && native ? { router_profile_id: native } : {}),
          enroll: action === 'enroll',
        })
        setResult(data)
        if (action === 'enroll') {
          setCommunity('')
          await refresh()
          setMessage('Enrolled')
        }
      } else {
        await api.post(url + '/rules/' + action, { services })
        setPreview(undefined)
        if (action === 'remove') setServices(t.services)
        await refresh()
        setMessage(
          action === 'remove'
            ? 'Managed rules removed.'
            : action === 'manual'
              ? 'Saved for manual setup.'
              : 'Gateway rules verified. Test the services below.',
        )
      }
    } catch (err) {
      setMessage(getErrorMessage(err, 'Request failed. Refresh and check the gateway, permissions and device credentials.'))
    } finally {
      setBusy(false)
    }
  }
  const selectClass = 'max-w-full'
  return (
    <details
      className="border-t border-border-subtle pt-3"
      onToggle={(e) => {
        if (!e.currentTarget.open) {
          setCommunity('')
          reset()
        }
      }}
    >
      <summary className="cursor-pointer">
        {t.name} · {t.address} → {t.alias} · {t.device_id ? 'Enrolled' : 'Reserved'} ·{' '}
        {t.managed ? 'Managed rules' : 'Manual setup'}
      </summary>
      <Services
        disabled={busy}
        value={services}
        change={(v) => {
          setServices(v)
          setPreview(undefined)
          reset()
        }}
      />
      <Button disabled={busy || !services.length} onClick={() => act('preview')}>
        Review forwarding
      </Button>
      {preview && (
        <div className="my-3 space-y-3 rounded-lg bg-elevated p-4">
          <p>
            Allow only {t.source} through WireGuard to {t.alias}. Forward to {t.address} and
            translate the source to the gateway LAN address. Allow replies.
          </p>
          <ul>
            {services.map((s) => (
              <li key={s}>{labels[s]}</li>
            ))}
          </ul>
          <details>
            <summary>RouterOS 7 commands</summary>
            <pre className="overflow-x-auto text-xs">{preview.join('\n')}</pre>
          </details>
          <p>
            Automatic setup requires a pinned RouterOS gateway with SSH write access and wg-portal.
            Only this mapping’s tagged rules are replaced. Check earlier firewall drops and any
            older manual rules separately.
          </p>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              disabled={busy}
              checked={confirm}
              onChange={(e) => setConfirm(e.target.checked)}
            />
            I reviewed the changes to this gateway.
          </label>
          <div className="flex gap-2 flex-wrap">
            <Button disabled={busy || !confirm} onClick={() => act('apply')}>
              Apply to RouterOS gateway
            </Button>
            {!t.managed && (
              <Button variant="secondary" disabled={busy || !confirm} onClick={() => act('manual')}>
                Save for manual setup
              </Button>
            )}
          </div>
        </div>
      )}
      {dirty ? (
        <p className="my-3">Apply or save the selected services before testing.</p>
      ) : (
        <>
          <div className="flex flex-wrap gap-2 my-3">
            {snmp && (
              <>
                <NativeSelect
                  disabled={busy}
                  className={selectClass}
                  aria-label="SNMP device credential"
                  value={profile}
                  onChange={(e) => {
                    setProfile(e.target.value)
                    setCommunity('')
                    reset()
                  }}
                >
                  <option value="">Use a v2c community or skip SNMP</option>
                  {profiles
                    .filter((p) => ['snmp_v2c', 'snmp_v3'].includes(p.credential_type))
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} · {p.credential_type === 'snmp_v3' ? 'v3' : 'v2c'}
                      </option>
                    ))}
                </NativeSelect>
                {!profile && (
                  <Input
                    type="password"
                    disabled={busy}
                    autoComplete="off"
                    aria-label="Read-only SNMP v2c community"
                    placeholder="Read-only v2c community"
                    className={selectClass}
                    value={community}
                    onChange={(e) => {
                      setCommunity(e.target.value)
                      reset()
                    }}
                  />
                )}
              </>
            )}
            {router && !t.device_id && (
              <NativeSelect
                className={selectClass}
                aria-label="RouterOS device credential"
                disabled={busy}
                value={native}
                onChange={(e) => {
                  setNative(e.target.value)
                  reset()
                }}
              >
                <option value="">RouterOS · port check only</option>
                {profiles
                  .filter((p) => p.credential_type === 'routeros')
                  .map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
              </NativeSelect>
            )}
          </div>
          {(snmp || router) && (
            <p className="text-text-muted mb-2">
              Create device credentials in Settings → Device credentials. A selected RouterOS device credential takes
              priority for polling.
            </p>
          )}
          {services.includes('winbox') && (
            <p className="mb-2">
              Allow the gateway LAN source and WinBox on the intended device account. Confirm login
              from Device details → Remote. TOD leaves account permissions unchanged.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button disabled={busy} onClick={() => act('test')}>
              {services.join() === 'ping,snmp' ? 'Test ping and SNMP' : 'Test selected services'}
            </Button>
            {!t.device_id && (snmp || router) && (
              <Button
                disabled={busy || !(result?.can_enroll ?? result?.sys_object_id)}
                onClick={() => act('enroll')}
              >
                Enroll and start polling
              </Button>
            )}
          </div>
          {result && (
            <ul className="my-2" aria-live="polite">
              {services.includes('ping') && (
                <li>
                  Ping · {result.ping == null ? 'Unavailable' : result.ping ? 'Reply' : 'No reply'}
                </li>
              )}
              {Object.entries(result.checks ?? {}).map(([s, value]) => (
                <li key={s}>
                  {labels[s as Service]} · {value}
                </li>
              ))}
              {result.sys_object_id && (
                <li>
                  {result.sys_name} · {result.sys_object_id}
                </li>
              )}
            </ul>
          )}
        </>
      )}
      <p role="status">{message}</p>
      <details className="mt-3 space-y-2">
        <summary>Remove mapping</summary>
        {t.managed ? (
          <>
            <p>
              Removing managed rules interrupts forwarded services. Deleting the enrolled device
              also removes these rules.
            </p>
            <Button
              variant="secondary"
              disabled={busy}
              onClick={async () => {
                if (
                  await confirmAction('Remove managed rules for ' + t.name + '? Forwarding will stop.')
                )
                  void act('remove')
              }}
            >
              Remove managed rules
            </Button>
          </>
        ) : (
          <>
            <p>
              Remove manual forwarding before releasing the alias. Check legacy rules tagged
              tod-monitor-{t.alias} separately.
            </p>
            <pre className="overflow-x-auto text-xs">{t.remove.join('\n')}</pre>
            <label>
              <input
                type="checkbox"
                checked={manualRemoved}
                onChange={(e) => setManualRemoved(e.target.checked)}
              />{' '}
              No manual rules remain for this alias.
            </label>
          </>
        )}
        {t.device_id ? (
          <p>Remove the enrolled device before releasing its address.</p>
        ) : (
          <Button
            disabled={busy || (!t.managed && !manualRemoved)}
            onClick={async () => {
              if (await confirmAction('Release ' + t.alias + ' and remove its managed rules?'))
                void act('release')
            }}
          >
            Release address
          </Button>
        )}
      </details>
    </details>
  )
}
