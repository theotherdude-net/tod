import { Choice, CreateItem, DeleteItem } from './SiteOperations'
import { useOptions, readable, titles } from './siteChoices'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { Button } from '@/components/ui/button'

const sections = {
  networks: 'Networks',
  wifi: 'Wi-Fi',
  dns: 'DNS',
  firewall: 'Firewall policies',
  zones: 'Firewall zones',
  acl: 'ACL rules',
  lists: 'Traffic lists',
}
type Section = keyof typeof sections
type Item = {
  id: string
  name: string
  enabled: boolean | null
  system: boolean
  type?: string
  vlan?: number
}
type Value = string | number | boolean
type Settings = {
  values: Record<string, Value>
  revision: string | null
  cloneable?: boolean
  deletable?: boolean
  action?: string
}
const labels: Record<string, string> = {
  name: 'Name',
  description: 'Description',
  enabled: 'Enabled',
  vlanId: 'VLAN ID',
  isolationEnabled: 'Network isolation',
  internetAccessEnabled: 'Internet access',
  mdnsForwardingEnabled: 'mDNS forwarding',
  cellularBackupEnabled: 'Cellular backup',
  leaseTimeSeconds: 'DHCP lease (seconds)',
  domainName: 'DHCP domain',
  pingConflictDetectionEnabled: 'DHCP ping conflict detection',
  hideName: 'Hide SSID',
  clientIsolationEnabled: 'Client isolation',
  bandSteeringEnabled: 'Band steering',
  multicastToUnicastConversionEnabled: 'Convert multicast to unicast',
  uapsdEnabled: 'U-APSD',
  arpProxyEnabled: 'ARP proxy',
  bssTransitionEnabled: 'BSS transition',
  mloEnabled: 'Multi-link operation',
  advertiseDeviceName: 'Advertise device name',
  channel2gLockedTo6: 'Lock 2.4 GHz to channel 6',
  dtimPeriod2gLockedTo3: 'Lock 2.4 GHz DTIM to 3',
  domain: 'Domain',
  ipv4Address: 'IPv4 address',
  ipv6Address: 'IPv6 address',
  mailServerDomain: 'Mail server',
  targetDomain: 'Target domain',
  priority: 'Priority',
  ttlSeconds: 'TTL (seconds)',
  loggingEnabled: 'Logging',
  reportFlowEnabled: 'Flow reporting',
}
const label = (path: string) => titles[path] ?? labels[path.split('.').at(-1)!] ?? path
const display = (v: Value) => (typeof v === 'boolean' ? (v ? 'On' : 'Off') : String(v))
const timeout = 90000
const input = 'rounded border border-border bg-panel px-3 py-2 min-w-0 text-sm'

function Fields({
  url,
  site,
  item,
  refresh,
}: {
  url: string
  site: string
  item: Item
  refresh: () => void
}) {
  const options = useOptions(url)
  const [draft, setDraft] = useState<Record<string, Value>>({})
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [review, setReview] = useState(false)
  const [failed, setFailed] = useState(false)
  const q = useQuery({
    queryKey: ['site-item', url],
    queryFn: async () => (await api.get<Settings>(url, { timeout })).data,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    staleTime: Infinity,
    gcTime: 0,
  })
  if (q.isError)
    return (
      <p role="alert">
        Could not read settings. <button onClick={() => void q.refetch()}>Retry</button>
      </p>
    )
  if (!q.data) return <p>Reading settings…</p>
  const { values, revision } = q.data
  const describe = (v: Value) => (typeof v === 'string' ? readable(v, options) : display(v))
  const changes = Object.entries(draft).filter(([key, value]) => values[key] !== value)
  const invalid = changes.some(
    ([key, v]) =>
      typeof v !== typeof values[key] ||
      (typeof v === 'number' && !Number.isSafeInteger(v)) ||
      (typeof v === 'string' && key !== 'description' && !v.trim()),
  )
  function set(key: string, v: Value) {
    setDraft({ ...draft, [key]: v })
    setNotice('')
  }
  async function save() {
    if (!revision || busy || failed || invalid || !review || !changes.length) return
    setBusy(true)
    try {
      await api.put(url, { revision, changes: Object.fromEntries(changes) }, { timeout: 150000 })
      setNotice('Saved and verified in UniFi Network.')
      setDraft({})
      refresh()
      await q.refetch()
    } catch (e) {
      const code = (e as { response?: { status: number } }).response?.status
      setNotice(
        code === 409
          ? 'The settings changed or another edit is in progress. Reload to review.'
          : code === 422
            ? 'Invalid value. Check the setting and its allowed range.'
            : 'Save unverified. Check UniFi Network and key permissions before retrying.',
      )
      setFailed(code !== 422)
    } finally {
      setBusy(false)
      setReview(false)
    }
  }
  return (
    <div className="rounded-lg bg-elevated/40 p-4 space-y-3">
      {q.data.action && <p>Rule action · {q.data.action}. Conditions not shown are preserved.</p>}
      {!revision && (
        <p className="text-text-secondary">
          Read-only. This account, site or configuration does not support editing here.
        </p>
      )}
      {review ? (
        <div className="space-y-2">
          <h4 className="font-semibold">
            Review changes to {item.name} · {site}
          </h4>
          {changes.map(([k, v]) => (
            <p key={k} className="break-words">
              {label(k)} · {describe(values[k])} → {describe(v)}
            </p>
          ))}
          <p className="text-warning">
            These changes take effect across the site immediately and may interrupt access. No
            automatic rollback.
          </p>
          <div className="flex gap-2">
            <Button disabled={busy} variant="outline" onClick={() => setReview(false)}>
              Back
            </Button>
            <Button disabled={busy} onClick={() => void save()}>
              {busy ? 'Verifying…' : 'Apply to site'}
            </Button>
          </div>
        </div>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2">
            {Object.entries(values).map(([key, v]) =>
              revision && !failed && key in titles && !['name', 'vlanId'].includes(key) ? (
                <Choice
                  key={key}
                  field={key}
                  value={String(draft[key] ?? v)}
                  options={options}
                  set={(value) => set(key, value)}
                />
              ) : (
                <label key={key} className="flex items-center justify-between gap-3">
                  <span>{label(key)}</span>
                  {typeof v === 'boolean' ? (
                    <input
                      type="checkbox"
                      disabled={!revision || failed}
                      checked={Boolean(draft[key] ?? v)}
                      onChange={(e) => set(key, e.target.checked)}
                    />
                  ) : (
                    <input
                      className={input + ' w-1/2'}
                      disabled={!revision || failed}
                      type={typeof v === 'number' ? 'number' : 'text'}
                      value={String(draft[key] ?? v)}
                      onChange={(e) =>
                        set(
                          key,
                          typeof v === 'number' && e.target.value !== ''
                            ? Number(e.target.value)
                            : e.target.value,
                        )
                      }
                    />
                  )}
                </label>
              ),
            )}
          </div>
          {revision && !failed && (
            <Button size="sm" disabled={invalid || !changes.length} onClick={() => setReview(true)}>
              Review changes
            </Button>
          )}
          {revision && !failed && !changes.length && q.data.cloneable && (
            <CreateItem
              url={url.slice(0, url.lastIndexOf('/'))}
              site={site}
              refresh={refresh}
              template={{ ...item, revision }}
            />
          )}
          {revision &&
            !failed &&
            !changes.length &&
            (q.data.deletable ? (
              <DeleteItem url={url} site={site} item={item} revision={revision} refresh={refresh} />
            ) : (
              <p className="text-xs text-text-secondary">
                Disable this item or empty the zone before deletion.
              </p>
            ))}
          {failed && (
            <Button
              size="sm"
              disabled={q.isFetching}
              onClick={async () => {
                if ((await q.refetch()).isSuccess) {
                  setDraft({})
                  setFailed(false)
                  setNotice('')
                }
              }}
            >
              Reload settings
            </Button>
          )}
        </>
      )}
      {notice && <p role="status">{notice}</p>}
    </div>
  )
}

function Resources({ url, site, writable }: { url: string; site: string; writable: boolean }) {
  const [open, setOpen] = useState('')
  const [filter, search] = useState('')
  const q = useQuery({
    queryKey: ['site-list', url],
    queryFn: async () => (await api.get<Item[]>(url, { timeout })).data,
    retry: false,
    refetchOnWindowFocus: false,
  })
  if (q.isError)
    return (
      <p role="alert">
        Unavailable. Check controller support and key permissions.{' '}
        <button onClick={() => void q.refetch()}>Retry</button>
      </p>
    )
  if (!q.data) return <p>Loading site settings…</p>

  const items = q.data
    .filter((i) => i.name.toLowerCase().includes(filter.toLowerCase()))
    .sort((a, b) => Number(a.system) - Number(b.system))
  return (
    <div className="space-y-2">
      {writable && <CreateItem url={url} site={site} refresh={() => void q.refetch()} />}
      {writable && url.endsWith('/wifi') && (
        <p>
          To create Wi-Fi, open a protected broadcast and choose Create Wi-Fi from this broadcast.
        </p>
      )}
      {q.data.length > 8 && (
        <input
          className={input}
          placeholder="Filter by name"
          aria-label="Filter by name"
          value={filter}
          onChange={(e) => search(e.target.value)}
        />
      )}
      {!items.length && <p>{q.data.length ? 'No matching settings.' : 'None configured.'}</p>}
      {items.map((i) => (
        <div key={i.id} className="border-b py-2">
          <div className="flex items-center justify-between gap-3 pb-2">
            <span className="break-all">
              {i.name}
              {i.vlan != null ? ' · VLAN ' + i.vlan : ''}
              {i.type ? ' · ' + i.type.replaceAll('_', ' ') : ''}
              {i.enabled != null ? (i.enabled ? ' · Enabled' : ' · Disabled') : ''}
              {i.system ? ' · System' : ''}
            </span>
            <Button
              size="sm"
              variant="outline"
              aria-expanded={open === i.id}
              onClick={() => setOpen(open === i.id ? '' : i.id)}
            >
              {open === i.id ? 'Close' : i.system || !writable ? 'View' : 'Review settings'}
            </Button>
          </div>
          {open === i.id && (
            <Fields url={url + '/' + i.id} item={i} site={site} refresh={() => void q.refetch()} />
          )}
        </div>
      ))}
    </div>
  )
}

export function SiteEditor({
  base,
  site,
  writable,
}: {
  base: string
  site: string
  writable: boolean
}) {
  const [section, select] = useState<Section>('networks')
  return (
    <div className="space-y-4">
      <nav aria-label="Site configuration" className="flex flex-wrap gap-2">
        {(Object.keys(sections) as Section[]).map((k) => (
          <button
            key={k}
            aria-pressed={k === section}
            className={
              'border-b-2 px-2 py-2 ' +
              (k === section
                ? 'border-accent text-accent'
                : 'border-transparent text-text-secondary')
            }
            onClick={() => select(k)}
          >
            {sections[k]}
          </button>
        ))}
      </nav>
      <Resources key={section} url={base + '/' + section} site={site} writable={writable} />
    </div>
  )
}
