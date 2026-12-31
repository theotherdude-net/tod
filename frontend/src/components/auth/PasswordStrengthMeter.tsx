/**
 * Shows how strong a new password is, with suggestions while it is too weak.
 * The caller checks the password; see lib/passwordStrength.
 */

import type { PasswordCheck } from '@/lib/passwordStrength'
import { cn } from '@/lib/utils'

// ---------------------------------------------------------------------------
// Score configuration
// ---------------------------------------------------------------------------

const SCORE_CONFIG: Record<
  number,
  { label: string; color: string; barColor: string }
> = {
  0: {
    label: 'Very Weak',
    color: 'text-error',
    barColor: 'bg-error',
  },
  1: {
    label: 'Weak',
    color: 'text-chart-2',
    barColor: 'bg-chart-2',
  },
  2: {
    label: 'Fair',
    color: 'text-warning',
    barColor: 'bg-warning',
  },
  3: {
    label: 'Strong',
    color: 'text-success',
    barColor: 'bg-success',
  },
  4: {
    label: 'Very Strong',
    color: 'text-success',
    barColor: 'bg-success',
  },
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

interface PasswordStrengthMeterProps {
  result: ReturnType<PasswordCheck>
  className?: string
}

export function PasswordStrengthMeter({
  result,
  className,
}: PasswordStrengthMeterProps) {
  const { score, feedback } = result
  const config = SCORE_CONFIG[score] ?? SCORE_CONFIG[0]!

  return (
    <div className={cn('space-y-1.5', className)}>
      {/* Segmented strength bar */}
      <div className="flex gap-1">
        {[0, 1, 2, 3].map((segment) => (
          <div
            key={segment}
            className={cn(
              'h-1 flex-1 rounded-full transition-colors duration-200',
              segment <= score ? config.barColor : 'bg-elevated',
            )}
          />
        ))}
      </div>

      {/* Score label */}
      <div className="flex items-center justify-between" aria-live="polite" aria-atomic="true">
        <span className={cn('text-xs font-medium', config.color)}>
          {config.label}
        </span>
      </div>

      {/* Feedback suggestions for weak passwords */}
      {score < 3 && (feedback.warning || feedback.suggestions.length > 0) && (
        <div className="text-xs text-text-muted space-y-0.5">
          {feedback.warning && (
            <p className="text-text-secondary">{feedback.warning}</p>
          )}
          {feedback.suggestions.map((suggestion, i) => (
            <p key={i}>{suggestion}</p>
          ))}
        </div>
      )}
    </div>
  )
}
