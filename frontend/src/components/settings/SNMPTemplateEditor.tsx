import { useRef, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { snmpProfilesApi, type OIDNode, type SNMPProfileResponse } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { counted } from '@/lib/utils'
import { OIDTreeBrowser } from './OIDTreeBrowser'
import { ProfileTestPanel } from './ProfileTestPanel'
import { CATEGORIES, groupsFrom, often, SPEEDS, TYPES, type Reading, type Speed } from './snmpTemplate'

const card = 'rounded-lg border border-border bg-panel px-6 py-5'

export function SNMPTemplateEditor({ tenantId, from, copy = false, devices = 0, onClose }: {
  tenantId: string
  /** The saved one to change or copy, with its contents. */
  from?: SNMPProfileResponse
  copy?: boolean
  /** How many devices use it. Only the list knows. */
  devices?: number
  onClose: () => void
}) {
  const editing = from && !copy ? from.id : null
  const contents = from?.profile_data as Record<string, unknown> | undefined
  const [start] = useState(() => ({
    name: from ? from.name + (copy ? ' (custom)' : '') : '',
    description: from?.description ?? '',
    category: from?.category ?? 'generic',
    groups: groupsFrom(contents),
  }))
  const [it, setIt] = useState(start)
  const [adding, setAdding] = useState({ oid: '', name: '', type: 'gauge32', speed: 'standard' as Speed })
  const [refused, setRefused] = useState('')
  const [treeSpeed, setTreeSpeed] = useState<Speed>('standard')
  const file = useRef<HTMLInputElement>(null)

  const readings = SPEEDS.flatMap(speed => it.groups[speed].scalars.map(reading => ({ speed, reading })))
  const chosen = new Set(readings.map(r => r.reading.oid))
  const tables = SPEEDS.reduce((n, speed) => n + it.groups[speed].tables.length, 0)

  const change = (speed: Speed, scalars: (now: Reading[]) => Reading[]) =>
    setIt(now => ({ ...now, groups: { ...now.groups, [speed]: { ...now.groups[speed], scalars: scalars(now.groups[speed].scalars) } } }))
  const drop = (oid: string) => SPEEDS.forEach(speed => change(speed, now => now.filter(r => r.oid !== oid)))

  const save = useMutation({
    mutationFn: async () => {
      const data = {
        name: it.name.trim(),
        // An emptied field is sent as empty, or the old value would stay.
        description: it.description.trim() || null,
        category: it.category,
        // Everything this editor does not show is kept as it was.
        profile_data: { version: 1, ...contents, poll_groups: { ...(contents?.poll_groups as object), ...it.groups } },
      }
      await (editing ? snmpProfilesApi.update(tenantId, editing, data) : snmpProfilesApi.create(tenantId, data))
    },
    onSuccess: () => {
      toast({ title: 'SNMP collection template saved' })
      onClose()
    },
  })
  const parse = useMutation({ mutationFn: (mib: File) => snmpProfilesApi.parseMib(tenantId, mib) })

  function add() {
    const oid = adding.oid.trim().replace(/^\./, '')
    if (!/^\d+(\.\d+)+$/.test(oid)) return setRefused('An OID is numbers and dots, like 1.3.6.1.2.1.1.3.0.')
    if (chosen.has(oid)) return setRefused('That OID is collected already.')
    change(adding.speed, now => [...now, { oid, name: adding.name.trim(), type: adding.type }])
    setAdding({ ...adding, oid: '', name: '' })
    setRefused('')
  }
  const speeds = SPEEDS.map(speed => <option key={speed} value={speed}>{often(it.groups[speed])}</option>)
  const set = (field: 'name' | 'description') => (e: { target: { value: string } }) => setIt({ ...it, [field]: e.target.value })

  return (
    <>
      <PageHeader>{editing ? 'Edit SNMP collection template' : 'New SNMP collection template'}</PageHeader>
      <p className="mt-2 text-text-secondary">
        {copy ? `A copy of ${from?.name}. The original stays as it is.` : editing && devices
          ? `${counted(devices, 'device uses', 'devices use')} it. A change applies to all of them.` : 'What TOD reads from one kind of SNMP device.'}
      </p>
      <div className="mt-6 space-y-8 text-sm">
        <section className={card + ' grid gap-5 sm:grid-cols-2'}>
          <div>
            <Label htmlFor="template-name">Name of this SNMP collection template</Label>
            <Input id="template-name" className="mt-2" placeholder="Edge switch" value={it.name} onChange={set('name')} />
          </div>
          <div>
            <Label htmlFor="template-kind">Kind of device</Label>
            <NativeSelect id="template-kind" className="mt-2 w-full" value={it.category} onChange={e => setIt({ ...it, category: e.target.value })}>
              {Object.entries(CATEGORIES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </NativeSelect>
          </div>
          <div className="sm:col-span-2">
            <Label htmlFor="template-description">Description</Label>
            <Input id="template-description" className="mt-2" value={it.description} onChange={set('description')} />
          </div>
        </section>

        <section aria-labelledby="collects">
          <h2 id="collects" className="mb-3 text-base font-semibold">What it collects</h2>
          {readings.length ? (
            <ul className="max-h-[28rem] divide-y divide-border-subtle overflow-y-auto rounded-lg border border-border bg-panel">
              {readings.map(({ speed, reading }) => (
                <li key={speed + reading.oid} className="grid items-center gap-x-6 gap-y-1 px-6 py-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_6rem_8rem_auto]">
                  <span className="font-medium [overflow-wrap:anywhere]">{reading.name}</span>
                  <span className="tabular-nums text-text-secondary [overflow-wrap:anywhere]">{reading.oid}</span>
                  <span className="text-text-secondary">{TYPES[reading.type] ?? reading.type}</span>
                  <span className="text-text-secondary">{often(it.groups[speed])}</span>
                  <Button size="sm" variant="ghost" className="justify-self-start" aria-label={'Remove ' + reading.name} onClick={() => drop(reading.oid)}>Remove</Button>
                </li>
              ))}
            </ul>
          ) : <p className="text-text-secondary">No single values yet. Add an OID below, or choose from a vendor’s MIB file.</p>}
          {tables > 0 && <p className="mt-2 text-text-secondary">It also reads {counted(tables, 'table', 'tables')}, such as interfaces. They are kept and cannot be changed here.</p>}
          <form className="mt-4 grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_8rem_9rem_auto]" onSubmit={e => { e.preventDefault(); add() }}>
            <div>
              <Label htmlFor="reading-oid">OID</Label>
              <Input id="reading-oid" className="mt-2" autoComplete="off" placeholder="1.3.6.1.2.1.1.3.0" value={adding.oid} onChange={e => { setAdding({ ...adding, oid: e.target.value }); setRefused('') }} />
            </div>
            <div>
              <Label htmlFor="reading-name">Name</Label>
              <Input id="reading-name" className="mt-2" autoComplete="off" placeholder="uptime" value={adding.name} onChange={e => setAdding({ ...adding, name: e.target.value })} />
            </div>
            <div>
              <Label htmlFor="reading-type">Type</Label>
              <NativeSelect id="reading-type" className="mt-2 w-full" value={adding.type} onChange={e => setAdding({ ...adding, type: e.target.value })}>
                {Object.entries(TYPES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </NativeSelect>
            </div>
            <div>
              <Label htmlFor="reading-speed">How often</Label>
              <NativeSelect id="reading-speed" className="mt-2 w-full" value={adding.speed} onChange={e => setAdding({ ...adding, speed: e.target.value as Speed })}>{speeds}</NativeSelect>
            </div>
            <Button type="submit" variant="secondary" disabled={!adding.oid.trim() || !adding.name.trim()}>Add</Button>
          </form>
          {refused && <p role="alert" className="mt-2 text-error">{refused}</p>}
        </section>

        <section aria-labelledby="mib" className={card}>
          <h2 id="mib" className="text-base font-semibold">Choose from a MIB file</h2>
          <p className="mt-1 text-text-secondary">A vendor’s MIB names the values its devices offer. The standard ones are known already.</p>
          <input ref={file} type="file" accept=".mib,.txt,.my" className="hidden" aria-label="MIB file" onChange={e => {
            const mib = e.target.files?.[0]
            if (mib) parse.mutate(mib)
            e.target.value = ''
          }} />
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <Button variant="secondary" disabled={parse.isPending} onClick={() => file.current?.click()}>{parse.isPending ? 'Reading…' : 'Open a MIB file'}</Button>
            {parse.data && (
              <label className="flex items-center gap-2">
                Collect what you tick
                <NativeSelect value={treeSpeed} onChange={e => setTreeSpeed(e.target.value as Speed)}>{speeds}</NativeSelect>
              </label>
            )}
          </div>
          {parse.isError && <p role="alert" className="mt-3 text-error">{getErrorMessage(parse.error, 'The file could not be read. It may need another MIB that is missing.')}</p>}
          {parse.data && (
            <div className="mt-4">
              <p className="mb-2">{parse.data.module_name}, {counted(parse.data.node_count, 'value', 'values')}</p>
              <OIDTreeBrowser nodes={parse.data.nodes} selectedOids={chosen} onToggleOid={(oid: string, node: OIDNode) => {
                if (chosen.has(oid)) drop(oid)
                else change(treeSpeed, now => [...now, { oid, name: node.name, type: node.type ?? 'string' }])
              }} />
            </div>
          )}
        </section>

        {editing && <ProfileTestPanel tenantId={tenantId} profileId={editing} />}

        {save.isError && <p role="alert" className="text-error">{getErrorMessage(save.error, 'It was not saved.')}</p>}
        <div className="flex gap-2">
          <Button disabled={!it.name.trim() || save.isPending} onClick={() => save.mutate()}>{save.isPending ? 'Saving…' : 'Save'}</Button>
          <Button variant="secondary" disabled={save.isPending} onClick={async () => {
            if (JSON.stringify(it) === JSON.stringify(start) || await confirmAction('Leave without saving your changes?', undefined, 'Leave')) onClose()
          }}>Cancel</Button>
        </div>
      </div>
    </>
  )
}
