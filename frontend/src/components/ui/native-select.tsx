import type { ComponentProps } from 'react'
import { cn } from '@/lib/utils'

// Native option groups, keyboard interaction and mobile pickers stay intact.
export function NativeSelect({ className, ...props }: ComponentProps<'select'>) {
  return (
    <select
      {...props}
      className={cn(
        'tod-select min-w-0 rounded border border-border-default bg-panel px-2 text-text-primary',
        className,
      )}
    />
  )
}
