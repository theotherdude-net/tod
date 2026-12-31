import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-1.5 whitespace-nowrap font-medium focus-visible:outline-2 focus-visible:outline-accent focus-visible:outline-offset-2 disabled:pointer-events-none disabled:text-text-secondary disabled:bg-elevated disabled:border-border-default',
  {
    variants: {
      variant: {
        default: 'bg-accent text-primary-foreground hover:brightness-105 active:brightness-90 rounded-full',
        solid: 'bg-accent text-primary-foreground hover:brightness-105 active:brightness-90 rounded-full',
        destructive: 'bg-error/15 text-error hover:bg-error/20 active:bg-error/25 rounded-full',
        outline:
          'border border-transparent bg-elevated text-text-primary hover:bg-border-default active:brightness-95 rounded-full',
        secondary: 'bg-elevated text-text-primary hover:bg-border-default active:brightness-95 rounded-full',
        ghost: 'text-text-secondary hover:bg-elevated hover:text-text-primary active:bg-elevated rounded-full',
        link: 'text-accent underline-offset-4 hover:underline',
      },
      size: {
        default: 'min-h-9 px-4 text-sm',
        sm: 'min-h-8 px-3.5 text-sm',
        lg: 'h-9 px-4 text-sm',
        icon: 'h-8 w-8',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  },
)

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : 'button'
    return (
      <Comp className={cn(buttonVariants({ variant, size, className }))} ref={ref} {...props} />
    )
  },
)
Button.displayName = 'Button'

// eslint-disable-next-line react-refresh/only-export-components
export { Button, buttonVariants }
