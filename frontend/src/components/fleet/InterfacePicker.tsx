import { useState } from 'react'
import { api } from '@/lib/api'
import { Button } from '@/components/ui/button'

export type Selection = Record<string, string>
type Row = {
  index: number
  name: string
  label?: string
  alias?: string
  kind: string
  port?: number
  status: number
  bits: number
  unique: boolean
  selectable: boolean
  selected: boolean
}

export function InterfacePicker({
  url,
  body,
  onChange,
  disabled,
  readOnly = false,
}: {
  url: string
  body: object
  onChange: (value: Selection | null) => void
  disabled: boolean
  readOnly?: boolean
}) {
  const [rows, setRows] = useState<Row[]>([])
  const [picked, setPicked] = useState(new Set<string>())
  const [labels, setLabels] = useState(new Map<string, string>())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  function update(next: Set<string>, names = labels) {
    setPicked(next)
    setLabels(names)
    onChange(Object.fromEntries([...next].map((n) => [n, names.get(n) ?? ''])))
  }
  async function discover() {
    setBusy(true)
    setError('')
    onChange(null)
    setRows([])
    setSearch('')
    try {
      const { data } = await api.post<Row[]>(url, body, { timeout: 60000 })
      if (!data.length) {
        setError('No named interfaces were reported.')
        return
      }
      setRows(data)
      update(
        new Set(data.filter((r) => r.selected).map((r) => r.name)),
        new Map(data.map((r) => [r.name, r.label ?? ''])),
      )
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
      setError(
        typeof detail === 'string'
          ? detail
          : 'Could not discover interfaces. Check SNMP settings and reachability.',
      )
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="space-y-2 text-xs">
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={disabled || busy}
        onClick={() => void discover()}
      >
        {busy ? 'Discovering…' : rows.length ? 'Rediscover interfaces' : 'Discover interfaces'}
      </Button>
      {error && (
        <p role="alert" className="text-error">
          {error}
        </p>
      )}
      {rows.length > 0 && (
        <>
          <p role="status">
            {picked.size} of {rows.length} interfaces{' '}
            {readOnly
              ? 'configured. Read-only preview.'
              : 'selected. Ethernet and SFP are suggested. Verify the names before saving.'}
          </p>
          <div className="flex flex-wrap gap-3">
            <input
              type="search"
              aria-label="Filter interfaces"
              placeholder="Filter by name or type"
              className="min-w-0 flex-1 rounded border border-border bg-panel p-2"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {!readOnly && (
              <button
                type="button"
                className="text-accent"
                disabled={disabled}
                onClick={() => update(new Set(rows.filter((r) => r.selectable).map((r) => r.name)))}
              >
                Select all
              </button>
            )}
            {!readOnly && (
              <button
                type="button"
                className="text-accent"
                disabled={disabled}
                onClick={() => update(new Set())}
              >
                Clear
              </button>
            )}
          </div>
          <div className="max-h-64 overflow-y-auto divide-y divide-border rounded border border-border">
            {rows
              .filter((r) =>
                [r.name, r.alias, r.kind].join(' ').toLowerCase().includes(search.toLowerCase()),
              )
              .map((r) => (
                <div key={r.index} className="flex flex-wrap items-center gap-2 p-2">
                  <label className="flex min-w-0 flex-1 items-center gap-2">
                    <input
                      type="checkbox"
                      disabled={readOnly || !r.selectable || disabled}
                      checked={picked.has(r.name)}
                      onChange={(e) => {
                        const next = new Set(picked)
                        if (e.target.checked) next.add(r.name)
                        else next.delete(r.name)
                        update(next)
                      }}
                    />
                    <span className="break-all">
                      <strong>{r.name}</strong>
                      {r.port ? ' · Port ' + r.port : ''}
                      {r.alias ? ' · ' + r.alias : ''}
                      <span className="block text-text-secondary">
                        {r.kind} · {r.status === 1 ? 'Up' : r.status === 2 ? 'Down' : 'Unknown'} ·{' '}
                        {!r.unique
                          ? 'Ambiguous or unsupported name'
                          : r.bits
                            ? r.bits + '-bit'
                            : 'Missing counters'}
                      </span>
                    </span>
                  </label>
                  {!readOnly && picked.has(r.name) && (
                    <input
                      aria-label={'Label for ' + r.name}
                      placeholder="Optional label"
                      maxLength={80}
                      disabled={disabled}
                      className="w-32 rounded border border-border bg-panel p-1.5"
                      value={labels.get(r.name) ?? ''}
                      onChange={(e) => update(picked, new Map(labels).set(r.name, e.target.value))}
                    />
                  )}
                </div>
              ))}
          </div>
        </>
      )}
    </div>
  )
}
