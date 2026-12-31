import { useState } from 'react'
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { DeviceLink } from '@/components/ui/device-link'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'
import { auditLogsApi, type AuditLogEntry } from '@/lib/api'
import { cn, formatDateTime } from '@/lib/utils'
import { RunReport } from '../operations/BulkRun'
import { ExportButton, Facts, PER_PAGE, RangeFields, RecordList } from '../records/RecordParts'
import { rangeParams, useSettled } from '../records/recordRange'
import { actionWords } from './actionWords'

function Entry({ item, tenantId }: { item: AuditLogEntry; tenantId: string }) {
  const [open, setOpen] = useState(false)
  const run = item.resource_type === 'bulk' && item.resource_id
  return (
    <li>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex w-full flex-wrap items-center gap-x-4 gap-y-0.5 py-3 pl-4 pr-6 text-left hover:bg-elevated/60">
        <ChevronRight aria-hidden className={cn('size-4 shrink-0 text-text-muted', open && 'rotate-90')} />
        <span className="-ml-2 min-w-0 flex-1 basis-52 [overflow-wrap:anywhere]">
          <span className="font-medium">{actionWords(item.action)}</span>{' '}
          {item.device_name && <span className="text-text-secondary">{item.device_name}</span>}
        </span>{' '}
        <span className="min-w-0 text-text-secondary [overflow-wrap:anywhere] max-sm:basis-full max-sm:pl-6">{item.user_email ?? 'System or a removed user'}</span>{' '}
        <time className="text-text-muted max-sm:pl-6">{formatDateTime(item.created_at)}</time>
      </button>
      {open && (
        <div className="space-y-4 px-6 pb-4 pl-10">
          {item.device_id && item.device_name && <p>Device <DeviceLink tenantId={tenantId} deviceId={item.device_id} className="text-accent hover:underline">{item.device_name}</DeviceLink></p>}
          <Facts facts={{
            ...item.details,
            'From address': item.ip_address,
            Recorded: item.action,
            [item.resource_type ? 'ID of the ' + item.resource_type.replace(/_/g, ' ') : 'ID']: item.resource_id,
          }} />
          {run && <RunReport tenant={tenantId} id={run} readonly />}
        </div>
      )}
    </li>
  )
}

export function AuditLog({ tenantId }: { tenantId: string }) {
  const [page, setPage] = useState(1)
  const [action, setAction] = useState('')
  const [person, setPerson] = useState('')
  const [range, setRange] = useState({ from: '', to: '' })
  const user = useSettled(person.trim())
  // A new search starts from its newest entries.
  const refilter = <T,>(set: (value: T) => void) => (value: T) => { set(value); setPage(1) }
  const filters = { ...(action && { action }), ...(user && { user }), ...rangeParams(range) }
  const log = useQuery({
    queryKey: ['audit-logs', tenantId, page, filters],
    queryFn: () => auditLogsApi.list(tenantId, { ...filters, page, per_page: PER_PAGE }),
    placeholderData: keepPreviousData,
    retry: false,
  })
  const kinds = useQuery({ queryKey: ['audit-actions', tenantId], queryFn: () => auditLogsApi.actions(tenantId), staleTime: 60000 })
  const save = useMutation({ mutationFn: () => auditLogsApi.exportCsv(tenantId, filters) })

  return (
    <>
      <div className="mt-5 flex flex-wrap items-center gap-x-3 gap-y-2">
        <NativeSelect aria-label="Action" className="max-w-full" value={action} onChange={e => refilter(setAction)(e.target.value)}>
          <option value="">Every action</option>
          {(kinds.data ?? []).map(k => [actionWords(k), k]).sort(([a], [b]) => a.localeCompare(b)).map(([words, k]) => <option key={k} value={k}>{words}</option>)}
        </NativeSelect>
        <Input type="search" aria-label="Person" placeholder="Part of an email" className="w-48" value={person} onChange={e => refilter(setPerson)(e.target.value)} />
        <RangeFields range={range} onChange={refilter(setRange)} />
        <ExportButton total={log.data?.total ?? 0} run={save} />
      </div>
      <RecordList query={log} filtered={Object.keys(filters).length > 0} page={page} setPage={setPage}>
        {item => <Entry key={item.id} item={item} tenantId={tenantId} />}
      </RecordList>
    </>
  )
}
