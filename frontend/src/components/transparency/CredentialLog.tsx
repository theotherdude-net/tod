import { useState } from 'react'
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { Checkbox } from '@/components/ui/checkbox'
import { DeviceLink } from '@/components/ui/device-link'
import { NativeSelect } from '@/components/ui/native-select'
import { transparencyApi } from '@/lib/transparencyApi'
import { counted, formatDateTime } from '@/lib/utils'
import { ExportButton, PER_PAGE, RangeFields, RecordList } from '../records/RecordParts'
import { rangeParams } from '../records/recordRange'

const WORDS: Record<string, string> = {
  decrypt_credentials: 'Used a device’s sign-in', create_key_set: 'Created a person’s keys',
  poller_poll: 'Reading the device', system: 'No reason recorded',
}
const words = (code: string) => {
  const tidy = WORDS[code] ?? code.replace(/_/g, ' ')
  return tidy.charAt(0).toUpperCase() + tidy.slice(1)
}

function Days({ tenantId }: { tenantId: string }) {
  const [page, setPage] = useState(1)
  const days = useQuery({
    queryKey: ['transparency-days', tenantId, page],
    queryFn: () => transparencyApi.days(tenantId, { page, per_page: PER_PAGE }),
    placeholderData: keepPreviousData,
    retry: false,
  })
  return (
    <>
      <p className="text-sm text-text-secondary">TOD keeps each use for 90 days. Before that, it keeps how often each device’s sign-in was used on each day, in UTC.</p>
      <RecordList query={days} filtered={false} page={page} setPage={setPage}>
        {d => (
          <li key={[d.day, d.device_id, d.action, d.justification].join()} className="flex flex-wrap items-center gap-x-4 gap-y-0.5 px-6 py-3">
            <span className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
              <span className="font-medium">
                {d.device_id && d.device_name ? <DeviceLink tenantId={tenantId} deviceId={d.device_id}>{d.device_name}</DeviceLink> : d.device_id ? 'A deleted device' : 'No device'}
              </span>{' '}
              <span className="block text-text-secondary">{words(d.action)}, {words(d.justification).toLowerCase()}</span>
            </span>{' '}
            <span>{counted(d.uses, 'time', 'times')}</span>{' '}
            <time className="text-text-muted">{d.day}</time>
          </li>
        )}
      </RecordList>
    </>
  )
}

export function CredentialLog({ tenantId }: { tenantId: string }) {
  const [older, setOlder] = useState(false)
  const [page, setPage] = useState(1)
  const [reason, setReason] = useState('')
  const [action, setAction] = useState('')
  const [people, setPeople] = useState(false)
  const [range, setRange] = useState({ from: '', to: '' })
  const refilter = <T,>(set: (value: T) => void) => (value: T) => { set(value); setPage(1) }
  const filters = { ...(reason && { justification: reason }), ...(action && { action }), ...(people && { attributed_only: true }), ...rangeParams(range) }
  const log = useQuery({
    queryKey: ['transparency-logs', tenantId, page, filters],
    queryFn: () => transparencyApi.list(tenantId, { ...filters, page, per_page: PER_PAGE }),
    placeholderData: keepPreviousData,
    retry: false,
  })
  const stats = useQuery({ queryKey: ['transparency-stats', tenantId], queryFn: () => transparencyApi.stats(tenantId), staleTime: 60000 })
  const save = useMutation({ mutationFn: () => transparencyApi.exportCsv(tenantId, filters) })
  const choice = (label: string, all: string, value: string, set: (v: string) => void, counts: Record<string, number> = {}) => (
    <NativeSelect aria-label={label} className="max-w-full" value={value} onChange={e => refilter(set)(e.target.value)}>
      <option value="">{all}</option>
      {Object.keys(counts).sort().map(k => <option key={k} value={k}>{words(k)}, {counts[k].toLocaleString('en-US')}</option>)}
    </NativeSelect>
  )

  return (
    <>
      {stats.data && (
        <p className="mt-2 text-text-secondary">
          Used {counted(stats.data.total_events, 'time', 'times')} on {counted(stats.data.unique_devices, 'device', 'devices')},{' '}
          {stats.data.events_last_24h.toLocaleString('en-US')} in the last 24 hours.
        </p>
      )}
      {!!stats.data?.earlier_events && (
        <div role="group" aria-label="Part of the record" className="place-tabs !mb-0 mt-5">
          {[['Each use', false], ['Older than 90 days', true]].map(([label, value]) => (
            <button key={String(label)} type="button" aria-pressed={older === value} onClick={() => setOlder(value as boolean)}>{label}</button>
          ))}
        </div>
      )}
      {older ? <div className="mt-5"><Days tenantId={tenantId} /></div> : <>
      <div className="mt-5 flex flex-wrap items-center gap-x-3 gap-y-2">
        {choice('Reason', 'Every reason', reason, setReason, stats.data?.justification_breakdown)}
        {choice('Action', 'Every action', action, setAction, stats.data?.action_breakdown)}
        <RangeFields range={range} onChange={refilter(setRange)} />
        <label className="flex cursor-pointer items-center gap-2 text-sm">
          <Checkbox checked={people} onCheckedChange={on => refilter(setPeople)(on === true)} /> Only by a person
        </label>
        <ExportButton total={log.data?.total ?? 0} run={save} />
      </div>
      <RecordList query={log} filtered={Object.keys(filters).length > 0} page={page} setPage={setPage}>
        {item => (
          <li key={item.id} className="flex flex-wrap items-center gap-x-4 gap-y-0.5 px-6 py-3" title={item.correlation_id ? 'Correlation ID ' + item.correlation_id : undefined}>
            <span className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
              <span className="font-medium">
                {item.device_id && item.device_name ? <DeviceLink tenantId={tenantId} deviceId={item.device_id}>{item.device_name}</DeviceLink> : item.device_name ?? 'No device'}
              </span>{' '}
              <span className="block text-text-secondary">{words(item.action)}{item.justification && ', ' + words(item.justification).toLowerCase()}</span>
            </span>{' '}
            <span className="text-text-secondary">{item.operator_email ?? 'By TOD itself'}{item.ip_address && ' from ' + item.ip_address}</span>{' '}
            <time className="text-text-muted">{formatDateTime(item.created_at)}</time>
          </li>
        )}
      </RecordList>
      </>}
    </>
  )
}
