import { Input } from '@/components/ui/input'
import { dateTimeField } from '@/lib/utils'

export interface TimeRangeSelectorProps {
  value: string // '1h' | '6h' | '24h' | '7d' | '30d' | '90d' | 'custom'
  onChange: (range: string) => void
  customStart?: string // ISO string, only used when value === 'custom'
  customEnd?: string // ISO string, only used when value === 'custom'
  onCustomRangeChange?: (start: string, end: string) => void
}

const PRESETS = ['1h', '6h', '24h', '7d', '30d', '90d'] as const

/**
 * Returns start/end ISO strings for a given preset range or custom range.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function getTimeRange(
  range: string,
  customStart?: string,
  customEnd?: string,
): { start: string; end: string } {
  if (range === 'custom' && customStart && customEnd) {
    return { start: customStart, end: customEnd }
  }

  const end = new Date()
  const start = new Date(end)

  switch (range) {
    case '1h':
      start.setHours(start.getHours() - 1)
      break
    case '6h':
      start.setHours(start.getHours() - 6)
      break
    case '24h':
      start.setHours(start.getHours() - 24)
      break
    case '7d':
      start.setDate(start.getDate() - 7)
      break
    case '30d':
      start.setDate(start.getDate() - 30)
      break
    case '90d':
      start.setDate(start.getDate() - 90)
      break
    default:
      start.setHours(start.getHours() - 6)
  }

  return { start: start.toISOString(), end: end.toISOString() }
}

/**
 * Returns refetchInterval (ms) for short ranges, false for longer ones.
 * Per user decision: 1h and 6h auto-refresh every 60 seconds.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function shouldAutoRefresh(range: string): number | false {
  if (range === '1h' || range === '6h') return 60_000
  return false
}

/** How often a live chart is read: about as often as its range gains a point, so long ranges cost little. */
// eslint-disable-next-line react-refresh/only-export-components
export function refreshEvery(range: string): number {
  return ({ '1h': 30_000, '6h': 60_000, '24h': 300_000 } as Record<string, number>)[range] ?? 900_000
}

export function TimeRangeSelector({
  value,
  onChange,
  customStart = '',
  customEnd = '',
  onCustomRangeChange,
}: TimeRangeSelectorProps) {
  const handleCustomStartChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const newStart = e.target.value ? new Date(e.target.value).toISOString() : ''
    onChange('custom')
    onCustomRangeChange?.(newStart, customEnd)
  }

  const handleCustomEndChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const newEnd = e.target.value ? new Date(e.target.value).toISOString() : ''
    onChange('custom')
    onCustomRangeChange?.(customStart, newEnd)
  }

  return (
    <div className="space-y-2">
      {/* Preset buttons row */}
      <div role="group" aria-label="Time range" className="place-tabs !mb-0">
        {[...PRESETS, 'custom'].map((range) => (
          <button type="button" key={range} aria-pressed={value === range} onClick={() => onChange(range)}>
            {range === 'custom' ? 'Custom' : range}
          </button>
        ))}
      </div>

      {/* Custom date picker inputs */}
      {value === 'custom' && (
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <label className="flex items-center gap-2">
            Start
            <Input type="datetime-local" className="w-auto" value={customStart && dateTimeField(customStart)} onChange={handleCustomStartChange} />
          </label>
          <label className="flex items-center gap-2">
            End
            <Input type="datetime-local" className="w-auto" value={customEnd && dateTimeField(customEnd)} onChange={handleCustomEndChange} />
          </label>
        </div>
      )}
    </div>
  )
}
