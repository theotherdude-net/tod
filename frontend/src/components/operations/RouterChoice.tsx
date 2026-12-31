import { useMemo, useState } from 'react'
import type { DeviceGroupResponse } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { DeviceStatus } from '@/components/ui/device-status'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'

const SHOWN = 50

export interface Choosable {
  id: string
  hostname: string
  ip_address: string
  model: string | null
  status?: string
  groups?: { id: string }[]
}

/** Choose routers from a list that narrows by text, group and state. */
export function RouterChoice({ devices, groups = [], selected, onChange, hideStatus = false }: {
  devices: Choosable[]
  groups?: DeviceGroupResponse[]
  selected: Set<string>
  onChange: (ids: Set<string>) => void
  /** For a list whose states are all the same or not known. */
  hideStatus?: boolean
}) {
  const [term, setTerm] = useState('')
  const [group, setGroup] = useState('')
  const [status, setStatus] = useState('')
  const found = useMemo(() => {
    const find = term.trim().toLowerCase()
    return devices.filter(d =>
      (!group || d.groups?.some(g => g.id === group)) &&
      (!status || d.status === status) &&
      `${d.hostname} ${d.ip_address} ${d.model ?? ''}`.toLowerCase().includes(find))
  }, [devices, term, group, status])
  const all = found.length > 0 && found.every(d => selected.has(d.id))

  const change = (ids: string[], on: boolean) => {
    const next = new Set(selected)
    for (const id of ids) {
      if (on) next.add(id)
      else next.delete(id)
    }
    onChange(next)
  }

  return (
    <div>
      <div className="flex flex-wrap gap-2">
        <Input type="search" aria-label="Find a device" placeholder="Name, address or model" className="min-w-40 flex-1"
          value={term} onChange={e => setTerm(e.target.value)} />
        {groups.length > 0 && (
          <NativeSelect aria-label="Group" value={group} onChange={e => setGroup(e.target.value)}>
            <option value="">All groups</option>
            {groups.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}
          </NativeSelect>
        )}
        {!hideStatus && (
          <NativeSelect aria-label="Status" value={status} onChange={e => setStatus(e.target.value)}>
            <option value="">Online or not</option>
            <option value="online">Online</option>
            <option value="offline">Offline</option>
          </NativeSelect>
        )}
      </div>
      <div className="mt-3 flex min-h-9 items-center gap-3 text-sm">
        <label className="flex cursor-pointer items-center gap-3">
          <Checkbox checked={all} disabled={!found.length} onCheckedChange={on => change(found.map(d => d.id), on === true)} />
          Select all {found.length}
        </label>
        <span role="status" className="ml-auto text-text-secondary">{selected.size} selected</span>
        {selected.size > 0 && <Button size="sm" variant="ghost" onClick={() => onChange(new Set())}>Clear</Button>}
      </div>
      <ul className="mt-1 max-h-80 divide-y divide-border-subtle overflow-y-auto border-y border-border-subtle">
        {found.slice(0, SHOWN).map(d => (
          <li key={d.id}>
            <label className="flex cursor-pointer items-center gap-3 py-2.5 pr-3 text-sm hover:bg-elevated/60">
              <Checkbox checked={selected.has(d.id)} onCheckedChange={on => change([d.id], on === true)} />
              <span className="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]">{d.hostname}</span>{' '}
              {!hideStatus && d.status && d.status !== 'online' && <DeviceStatus status={d.status} />}{' '}
              <span className="text-text-secondary max-sm:hidden">{d.model}</span>{' '}
              <span className="min-w-28 text-right text-text-secondary">{d.ip_address}</span>
            </label>
          </li>
        ))}
      </ul>
      {!found.length && <p className="mt-3 text-sm text-text-secondary">No device matches.</p>}
      {found.length > SHOWN && (
        <p className="mt-3 text-sm text-text-muted">Showing {SHOWN} of {found.length}. Type part of a name to find the others.</p>
      )}
    </div>
  )
}
