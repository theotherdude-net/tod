import { useRef, useState, type KeyboardEvent } from 'react'
import { NativeSelect } from '@/components/ui/native-select'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { clockWords, kindWords, timeWords, truncationWords, type Entry, type Truncated } from './timelineWords'

export interface TimelineFilters {
  kinds: string[]
  device: string | null
}

export interface TimelineProps {
  entries: Entry[]
  /** The viewer's time zone. */
  zone: string
  /** Address of an entry's original, or null when it has none to open. */
  link: (entry: Entry) => string | null
  /** Kinds and devices offered as filters. */
  kinds: string[]
  devices: { id: string; hostname: string }[]
  filters: TimelineFilters
  onFilters: (filters: TimelineFilters) => void
  onOpen: (entry: Entry, index: number) => void
  truncated?: Truncated[]
  devicesLeftOut?: number
  /** Row that starts in the tab order. */
  start?: number
}

const severityClass: Record<string, string> = {
  critical: 'text-error',
  warning: 'text-warning',
  info: 'text-info',
}

export function Timeline({
  entries, zone, link, kinds, devices, filters, onFilters, onOpen, truncated = [], devicesLeftOut = 0, start = 0,
}: TimelineProps) {
  const [current, setCurrent] = useState(start)
  const [focused, setFocused] = useState<number | null>(null)
  const list = useRef<HTMLOListElement>(null)
  const filtered = filters.kinds.length > 0 || filters.device !== null

  const move = (to: number) => {
    const next = Math.max(0, Math.min(entries.length - 1, to))
    setCurrent(next)
    list.current?.querySelectorAll<HTMLElement>(':scope > li')[next]?.focus()
  }
  const onKey = (event: KeyboardEvent<HTMLLIElement>, index: number) => {
    if (event.target !== event.currentTarget || event.metaKey || event.ctrlKey || event.altKey) return
    if (event.key === 'j' || event.key === 'ArrowDown') move(index + 1)
    else if (event.key === 'k' || event.key === 'ArrowUp') move(index - 1)
    else if (event.key === 'Enter' && !entries[index].scope_withheld && link(entries[index])) onOpen(entries[index], index)
    else return
    event.preventDefault()
  }
  const toggleKind = (kind: string) =>
    onFilters({
      ...filters,
      kinds: filters.kinds.includes(kind) ? filters.kinds.filter(k => k !== kind) : [...filters.kinds, kind],
    })

  return (
    <div className="min-w-0 text-sm">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pb-2 text-xs">
        <fieldset className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <legend className="sr-only">Kinds</legend>
          {kinds.map(kind => (
            <label key={kind} className="flex items-center gap-1">
              <input type="checkbox" checked={filters.kinds.includes(kind)} onChange={() => toggleKind(kind)} />
              {kindWords(kind)}
            </label>
          ))}
        </fieldset>
        <NativeSelect
          aria-label="Device"
          value={filters.device ?? ''}
          onChange={event => onFilters({ ...filters, device: event.target.value || null })}
        >
          <option value="">All devices</option>
          {devices.map(device => <option key={device.id} value={device.id}>{device.hostname}</option>)}
        </NativeSelect>
      </div>

      {truncated.map(cut => <p key={cut.kind} className="text-xs text-text-secondary">{truncationWords(cut)}</p>)}
      {devicesLeftOut > 0 && (
        <p className="text-xs text-text-secondary">{devicesLeftOut.toLocaleString('en-US')} more devices are not included.</p>
      )}

      {entries.length === 0 && (
        <p className="flex items-center gap-3 py-3 text-text-secondary">
          {filtered ? 'No entries match these filters.' : 'No entries in this window.'}
          {filtered && (
            <Button variant="outline" size="sm" onClick={() => onFilters({ kinds: [], device: null })}>
              Clear filters
            </Button>
          )}
        </p>
      )}

      <ol ref={list} aria-label="Timeline" className="divide-y divide-border-subtle">
        {entries.map((entry, index) => {
          const when = timeWords(entry.at, zone)
          const newDay = index === 0 || timeWords(entries[index - 1].at, zone).day !== when.day
          const kind = kindWords(entry.kind)
          const href = entry.scope_withheld ? null : link(entry)
          return (
            <li
              key={`${entry.at} ${entry.kind} ${index}`}
              tabIndex={index === current ? 0 : -1}
              data-kind={entry.kind}
              onKeyDown={event => onKey(event, index)}
              onFocus={() => { setFocused(index); setCurrent(index) }}
              onBlur={() => setFocused(null)}
              className={cn(
                'grid grid-cols-[6.5rem_minmax(0,1fr)_auto] items-baseline gap-x-3 px-1 py-2 md:grid-cols-[6.5rem_10rem_minmax(0,1fr)_auto]',
                entry.kind === 'gap' && 'bg-elevated text-text-secondary',
              )}
            >
              <span className="font-mono tabular-nums">
                {newDay && <span className="block text-xs text-text-muted">{when.day}</span>}
                <time dateTime={entry.at} title={when.utc}>{when.time}</time>
              </span>
              <span className="truncate text-text-secondary max-md:col-span-2">{kind}</span>
              <span className="min-w-0 max-md:col-start-2">
                {entry.hostname && <span className="font-medium">{entry.hostname} </span>}
                {entry.scope_withheld
                  ? <span className="text-text-secondary">Withheld: your access does not include this evidence.</span>
                  : entry.title}
                {entry.vantage && <span className="text-text-secondary"> from {entry.vantage}</span>}
                {entry.severity && <span className={cn('ml-2 text-xs', severityClass[entry.severity])}>{entry.severity}</span>}
                {entry.late && <span className="ml-2 text-xs text-text-secondary">arrived late</span>}
                {focused === index && (
                  <span className="block text-xs text-text-muted">{when.utc} · {clockWords(entry.at_source)}</span>
                )}
              </span>
              {href && (
                <a href={href} aria-label={`Open original: ${kind}, ${entry.title}`} className="text-xs text-accent underline">
                  Open
                </a>
              )}
            </li>
          )
        })}
      </ol>
    </div>
  )
}
