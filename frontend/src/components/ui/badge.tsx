import * as React from 'react'
import { cn } from '@/lib/utils'

interface BadgeProps extends Omit<React.HTMLAttributes<HTMLSpanElement>, 'color'> {
  color?: string | null
}

function Badge({ className, color, children, ...props }: BadgeProps) {
  const style = color ? {
    color,
    backgroundColor: 'color-mix(in srgb, ' + color + ' 13%, transparent)',
  } : undefined
  return (
    <span
      className={cn(
        'inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium',
        !color && 'bg-elevated text-text-secondary',
        className,
      )}
      style={style}
      {...props}
    >
      {children}
    </span>
  )
}

export { Badge }
