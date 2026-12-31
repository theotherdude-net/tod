import { NativeSelect } from '@/components/ui/native-select'
import { useState } from 'react'
import { useOptions, readable, titles, type Options } from './siteChoices'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'

const input = 'rounded border border-border bg-panel p-2 text-sm min-w-0 max-w-full'
const days = ['MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN']
const timeout = 150000
type Option = { id: string; name: string }
type Choices = Record<string, string[]>
const controls: Choices = {
  protocol: ['Any', 'TCP', 'UDP'],
  ipVersion: ['IPV4', 'IPV6', 'IPV4_AND_IPV6'],
}
function DaySchedule({ value, set }: { value: string; set: (v: string) => void }) {
  const entries = new Map(value.split(', ').map((x) => [x.slice(0, 3), x.slice(4)]))
  function change(day: string, range: string) {
    entries.set(day, range)
    set(
      days
        .filter((d) => entries.get(d))
        .map((d) => d + ' ' + entries.get(d))
        .join(', ') || 'Off',
    )
  }
  return (
    <fieldset className="space-y-2 sm:col-span-2">
      <legend>Wi-Fi off schedule · site local time</legend>
      <p className="text-xs text-text-secondary">
        One off period per day. End after the start on the same day. Leave all days on to clear the
        schedule.
      </p>
      {days.map((day) => {
        const current = entries.get(day)
        const [start, end] = (current ?? '').split('-')
        return (
          <div className="flex flex-wrap gap-2 items-center" key={day}>
            <span className="w-10">{day}</span>
            <NativeSelect
              className={input}
              aria-label={day + ' schedule'}
              value={!current ? '' : current === 'ALL' ? 'ALL' : 'range'}
              onChange={(e) =>
                change(day, e.target.value === 'range' ? '01:00-06:00' : e.target.value)
              }
            >
              <option value="">On all day</option>
              <option value="ALL">Off all day</option>
              <option value="range">Off between</option>
            </NativeSelect>
            {end && (
              <>
                <input
                  className={input}
                  type="time"
                  aria-label={day + ' start'}
                  value={start}
                  onChange={(e) => change(day, e.target.value + '-' + end)}
                />{' '}
                to{' '}
                <input
                  className={input}
                  type="time"
                  aria-label={day + ' end'}
                  value={end}
                  onChange={(e) => change(day, start + '-' + e.target.value)}
                />
              </>
            )}
          </div>
        )
      })}
    </fieldset>
  )
}

export function Choice({
  field,
  value,
  options,
  set,
}: {
  field: string
  value: string
  options: Options
  set: (v: string) => void
}) {
  if (field === 'blackout') return <DaySchedule value={value} set={set} />
  if (field === 'states') {
    const current = value.split(', ')
    return (
      <fieldset className="sm:col-span-2">
        <legend>Connection states · none selected matches any</legend>
        {['NEW', 'ESTABLISHED', 'RELATED', 'INVALID'].map((s) => (
          <label key={s} className="mr-3">
            <input
              type="checkbox"
              checked={current.includes(s)}
              onChange={(e) =>
                set(
                  (e.target.checked
                    ? [...current.filter((v) => v !== 'Any'), s]
                    : current.filter((v) => v !== s)
                  ).join(', ') || 'Any',
                )
              }
            />{' '}
            {s}
          </label>
        ))}
      </fieldset>
    )
  }
  const ids = field.endsWith('zoneId')
    ? options.zones
    : field.endsWith('network')
      ? options.networks
      : null
  const names =
    controls[field] ??
    (field === 'network' && options.kind === 'wifi'
      ? ['Native']
      : field.endsWith('.network')
        ? ['Any']
        : [])
  return (
    <label className="flex items-center gap-2 justify-between">
      {field === 'network' && options.kind === 'acl' ? 'Source network' : (titles[field] ?? field)}
      {ids || names.length ? (
        <NativeSelect className={input + ' w-1/2'} value={value} onChange={(e) => set(e.target.value)}>
          <option disabled value="">
            Select…
          </option>
          {value && !names.includes(value) && !ids?.some((i) => i.id === value) && (
            <option value={value}>{value}</option>
          )}
          {names.map((n) => (
            <option key={n}>{n}</option>
          ))}
          {ids?.map((i) => (
            <option key={i.id} value={i.id}>
              {i.name}
            </option>
          ))}
        </NativeSelect>
      ) : (
        <input
          className={input + ' w-1/2'}
          value={value}
          placeholder="Comma-separated values"
          onChange={(e) => set(e.target.value)}
        />
      )}
    </label>
  )
}

const defaults: Record<string, Record<string, string>> = {
  networks: { name: '', vlanId: '' },
  dns: { name: '', address: '' },
  zones: { name: '' },
  lists: { name: '', ports: '' },
  acl: { name: '', network: '' },
  firewall: { name: '', 'source.zoneId': '', 'destination.zoneId': '', protocol: 'TCP', ports: '' },
  wifi: { name: '', network: 'Native' },
}
const descriptions: Record<string, string> = {
  networks: 'Unmanaged VLAN · disabled',
  dns: 'A or AAAA record · disabled',
  zones: 'Empty firewall zone',
  lists: 'Port list · comma-separated port numbers',
  acl: 'IPv4 block rule from the selected network to any destination · disabled',
  firewall: 'Block rule · IPv4 and IPv6 · logging on · disabled. Blank ports match all ports.',
  wifi: 'Disabled copy including the existing security settings, passphrase, AP selection and schedule. Choose the network for the new SSID.',
}
export function CreateItem({
  url,
  site,
  refresh,
  template,
}: {
  url: string
  site: string
  refresh: () => void
  template?: Option & { revision: string }
}) {
  const options = useOptions(url)
  const kind = options.kind
  const [form, update] = useState(defaults[kind] ?? {})
  const [step, go] = useState(0)
  const [busy, setBusy] = useState(false)
  const [notice, notify] = useState('')
  if (!defaults[kind] || (kind === 'wifi' && !template)) return null
  const valid = Object.entries(form).every(
    ([key, v]) => v.trim() || (key === 'ports' && kind === 'firewall'),
  )
  const fields = Object.keys(form)
  function title(k: string) {
    return k === 'name' && kind === 'dns'
      ? 'Domain'
      : k === 'ports' && kind === 'lists'
        ? 'Ports'
        : k === 'network' && kind === 'acl'
          ? 'Source network'
          : titles[k]
  }
  async function save() {
    if (busy || step !== 2 || !valid) return
    setBusy(true)
    const values: Record<string, string | number> = { ...form }
    if (kind === 'networks') values.vlanId = Number(form.vlanId)
    if (kind === 'firewall' && !values.ports) delete values.ports
    if (template) {
      values.template = template.id
      values.revision = template.revision
    }
    try {
      await api.post(url, { values }, { timeout })
      notify('Created and verified.')
      update(defaults[kind])
      go(0)
      refresh()
    } catch (e) {
      const code = (e as { response?: { status: number } }).response?.status
      notify(
        code === 422
          ? 'Invalid values. Check names, addresses and ports.'
          : code === 409
            ? 'Conflict. Check existing items and retry.'
            : 'Creation unverified. Check UniFi before trying again.',
      )
      go(1)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="space-y-3">
      {step === 0 ? (
        <Button
          size="sm"
          onClick={() => {
            notify('')
            go(1)
          }}
        >
          {template ? 'Create Wi-Fi from this broadcast' : 'Create new'}
        </Button>
      ) : (
        <div className="rounded border p-4 space-y-3">
          <h4 className="font-semibold">
            {step === 1 ? 'Create' : 'Review creation'} · {site}
            {template ? ' · Copy of ' + template.name : ''}
          </h4>
          <p>{descriptions[kind]}</p>
          {fields.map((k) =>
            step === 2 ? (
              <p key={k}>
                {title(k)} · {readable(form[k], options) || 'Any'}
              </p>
            ) : ['name', 'vlanId', 'address', 'ports'].includes(k) ? (
              <label className="flex items-center justify-between gap-2" key={k}>
                {title(k)}
                <input
                  className={input + ' w-1/2'}
                  type={k === 'vlanId' ? 'number' : 'text'}
                  value={form[k]}
                  onChange={(e) => update({ ...form, [k]: e.target.value })}
                />
              </label>
            ) : (
              <Choice
                key={k}
                field={k}
                value={form[k]}
                options={options}
                set={(v) => update({ ...form, [k]: v })}
              />
            ),
          )}
          <div className="flex gap-2">
            <Button size="sm" variant="outline" disabled={busy} onClick={() => go(step - 1)}>
              {step === 1 ? 'Cancel' : 'Back'}
            </Button>
            <Button
              size="sm"
              disabled={busy || !valid}
              onClick={() => (step === 1 ? go(2) : void save())}
            >
              {busy ? 'Verifying…' : step === 1 ? 'Review creation' : 'Create on site'}
            </Button>
          </div>
        </div>
      )}
      {notice && <p role="status">{notice}</p>}
    </div>
  )
}

export function DeleteItem({
  url,
  site,
  item,
  revision,
  refresh,
}: {
  url: string
  site: string
  item: Option
  revision: string
  refresh: () => void
}) {
  const [open, show] = useState(false)
  const [typed, type] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  async function remove() {
    if (busy || typed !== item.name) return
    setBusy(true)
    try {
      await api.delete(url, { data: { revision, confirm: item.id }, timeout })
      refresh()
    } catch (e) {
      const code = (e as { response?: { status: number } }).response?.status
      fail(
        code === 409
          ? 'Deletion blocked. Check dependencies and refresh the item.'
          : 'Deletion unverified. Check UniFi before retrying.',
      )
    } finally {
      setBusy(false)
    }
  }
  return open ? (
    <div className="space-y-3 rounded border border-error p-3">
      <p>
        Delete {item.name} from {site}? This cannot be undone. Review dependencies in UniFi first.
      </p>
      <label>
        Type the exact name to confirm{' '}
        <input className={input} value={typed} onChange={(e) => type(e.target.value)} />
      </label>
      <div className="flex gap-2">
        <Button size="sm" variant="outline" disabled={busy} onClick={() => show(false)}>
          Cancel
        </Button>
        <Button
          size="sm"
          disabled={busy || !!error || typed !== item.name}
          onClick={() => void remove()}
        >
          Delete from site
        </Button>
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  ) : (
    <button className="text-error" onClick={() => show(true)}>
      Delete…
    </button>
  )
}
