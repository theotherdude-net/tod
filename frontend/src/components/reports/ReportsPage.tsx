import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { reportsApi, type ReportRequest } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { RangeFields } from '../records/RecordParts'

const REPORTS: [type: ReportRequest['type'], title: string, about: string][] = [
  ['device_inventory', 'Device inventory', 'Every device as it is now, with its state and details'],
  ['metrics_summary', 'Metrics summary', 'How busy each device was: CPU, memory and other use'],
  ['alert_history', 'Alert history', 'The alerts, how serious they were and when they ended'],
  ['change_log', 'Change log', 'What people changed, from the audit log'],
]
const FORMATS = [['pdf', 'PDF, to read or print'], ['csv', 'CSV, for a spreadsheet']] as const
const day = (daysAgo: number) => new Date(Date.now() - daysAgo * 864e5).toISOString().slice(0, 10)

function Choice({ name, checked, onChange, children }: { name: string; checked: boolean; onChange: () => void; children: React.ReactNode }) {
  return (
    <label className="flex cursor-pointer items-start gap-3 py-2">
      <input type="radio" name={name} checked={checked} onChange={onChange} className="mt-1 accent-[hsl(var(--accent))]" />
      <span>{children}</span>
    </label>
  )
}

export function ReportsPage({ tenantId }: { tenantId: string }) {
  const [type, setType] = useState<ReportRequest['type']>('device_inventory')
  const [format, setFormat] = useState<ReportRequest['format']>('pdf')
  const [range, setRange] = useState(() => ({ from: day(30), to: day(0) }))
  const dated = type !== 'device_inventory'
  const wrong = dated && (!range.from || !range.to || range.from > range.to)
  const make = useMutation({
    mutationFn: () => reportsApi.generate(tenantId, {
      type,
      format,
      // Whole days in UTC, like every time inside the report.
      ...(dated && { date_from: range.from + 'T00:00:00.000Z', date_to: range.to + 'T23:59:59.999Z' }),
    }),
  })
  return (
    <form className="mt-6 max-w-2xl space-y-6 rounded-lg border border-border bg-panel p-6 text-sm" onSubmit={e => { e.preventDefault(); make.mutate() }}>
      <fieldset disabled={make.isPending}>
        <legend className="mb-1 font-semibold">Report</legend>
        {REPORTS.map(([key, title, about]) => (
          <Choice key={key} name="report" checked={type === key} onChange={() => setType(key)}>
            <span className="font-medium">{title}</span>{' '}
            <span className="block text-text-secondary">{about}</span>
          </Choice>
        ))}
      </fieldset>
      {dated && (
        <fieldset disabled={make.isPending}>
          <legend className="mb-2 font-semibold">Days</legend>
          <div className="flex flex-wrap gap-4"><RangeFields range={range} onChange={setRange} /></div>
          <p className="mt-2 text-text-muted">Both days are included. Days and times in reports are in UTC.</p>
          {wrong && <p role="alert" className="mt-2 text-error">Choose a start day on or before the end day.</p>}
        </fieldset>
      )}
      <fieldset disabled={make.isPending}>
        <legend className="mb-1 font-semibold">File</legend>
        {FORMATS.map(([key, title]) => <Choice key={key} name="format" checked={format === key} onChange={() => setFormat(key)}>{title}</Choice>)}
      </fieldset>
      {make.isError && <p role="alert" className="text-error">{getErrorMessage(make.error, 'The report was not made.')}</p>}
      <Button type="submit" disabled={make.isPending || wrong}>{make.isPending ? 'Making the report…' : 'Download'}</Button>
    </form>
  )
}
