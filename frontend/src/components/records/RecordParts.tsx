import type { UseMutationResult, UseQueryResult } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { getErrorMessage } from '@/lib/errors'
import type { Range } from './recordRange'

export const PER_PAGE = 50
/** The server stops an export here. */
const EXPORT_ROWS = 50_000

export function RangeFields({ range, onChange }: { range: Range; onChange: (range: Range) => void }) {
  return (['from', 'to'] as const).map(end => (
    <label key={end} className="flex items-center gap-2 text-sm text-text-secondary">
      {end === 'from' ? 'From' : 'To'}
      <Input type="date" className="w-auto" value={range[end]} max={end === 'from' ? range.to : undefined} min={end === 'to' ? range.from : undefined}
        onChange={e => onChange({ ...range, [end]: e.target.value })} />
    </label>
  ))
}

export function ExportButton({ total, run }: { total: number; run: UseMutationResult<void, Error, void> }) {
  return (
    <>
      <Button variant="secondary" disabled={run.isPending || !total} onClick={() => run.mutate()}>{run.isPending ? 'Exporting…' : 'Export'}</Button>
      {total > EXPORT_ROWS && <p className="w-full text-sm text-text-muted">An export holds the newest {EXPORT_ROWS.toLocaleString('en-US')} entries. Choose dates to reach older ones.</p>}
      {run.isError && <p role="alert" className="w-full text-sm text-error">{getErrorMessage(run.error, 'The export did not finish.')}</p>}
    </>
  )
}

/** The list, or what stands in its place, with the way to newer and older entries. */
export function RecordList<T>({ query, filtered, page, setPage, children }: {
  query: UseQueryResult<{ items: T[]; total: number }>
  filtered: boolean
  page: number
  setPage: (page: number) => void
  children: (item: T) => React.ReactNode
}) {
  const { data } = query
  if (!data) {
    return query.isError ? (
      <p role="alert" className="mt-5">
        {getErrorMessage(query.error, 'The entries did not load.')}{' '}
        <Button size="sm" variant="secondary" onClick={() => void query.refetch()}>Try again</Button>
      </p>
    ) : <p role="status" className="mt-5 text-text-secondary">Loading entries…</p>
  }
  if (!data.items.length) return <p className="mt-5 text-text-secondary">{filtered ? 'Nothing matches.' : 'Nothing recorded yet.'}</p>
  const first = (page - 1) * PER_PAGE + 1
  return (
    <div className="mt-5 text-sm">
      {query.isError && <p role="alert" className="mb-3">{getErrorMessage(query.error, 'The entries did not refresh.')}</p>}
      <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">{data.items.map(children)}</ul>
      <div className="mt-3 flex items-center gap-2 text-text-secondary">
        <Button size="sm" variant="secondary" disabled={page === 1} onClick={() => setPage(page - 1)}>Newer</Button>
        <Button size="sm" variant="secondary" disabled={first + data.items.length > data.total} onClick={() => setPage(page + 1)}>Older</Button>
        <span className="ml-1">{first.toLocaleString('en-US')} to {(first + data.items.length - 1).toLocaleString('en-US')} of {data.total.toLocaleString('en-US')}</span>
      </div>
    </div>
  )
}

/** Names and values. An absent value leaves its line out. */
export function Facts({ facts }: { facts: Record<string, unknown> }) {
  return (
    <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-[repeat(auto-fit,minmax(14rem,1fr))]">
      {Object.entries(facts).filter(([, v]) => v != null && v !== '').map(([name, value]) => (
        <div key={name} className="min-w-0">
          <dt className="text-text-muted">{name}</dt>
          <dd className="whitespace-pre-wrap [overflow-wrap:anywhere]">{typeof value === 'object' ? JSON.stringify(value, null, 1) : String(value)}</dd>
        </div>
      ))}
    </dl>
  )
}
