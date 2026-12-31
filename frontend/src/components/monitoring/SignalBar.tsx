import { cn } from '@/lib/utils'

interface SignalBarProps {
  signal: number
  label?: string
}

/**
 * Map dBm signal strength to a 0–100 quality percentage.
 * Range: -30 dBm (best) to -90 dBm (worst).
 */
function signalToPercent(signal: number): number {
  const clamped = Math.max(-90, Math.min(-30, signal))
  return ((clamped - -90) / (-30 - -90)) * 100
}

import { signalColor } from '../wireless/signal-color'

export function SignalBar({ signal, label }: SignalBarProps) {
  const pct = signalToPercent(signal)
  const textColor = signalColor(signal)
  const barColor = textColor === 'text-success' ? 'bg-success' : textColor === 'text-warning' ? 'bg-warning' : 'bg-error'

  return (
    <div className="space-y-1">
      {label && <div className="text-xs text-text-muted">{label}</div>}
      <div className="flex items-center gap-3">
        {/* Horizontal bar */}
        <div className="relative h-2 flex-1 rounded-full bg-elevated overflow-hidden">
          <div
            className={cn('h-full rounded-full transition-all', barColor)}
            style={{ width: `${pct}%` }}
            role="meter"
            aria-label={label || 'Signal strength'}
            aria-valuenow={signal ?? 0}
            aria-valuemin={-100}
            aria-valuemax={0}
          />
        </div>
        {/* dBm value */}
        <span className={cn('text-sm font-mono font-medium tabular-nums', textColor)}>
          {signal} dBm
        </span>
      </div>
    </div>
  )
}
