import * as React from 'react'
import * as DialogPrimitive from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import { cn } from '@/lib/utils'

const Dialog = DialogPrimitive.Root
const DialogTrigger = DialogPrimitive.Trigger
const DialogPortal = DialogPrimitive.Portal
const DialogClose = DialogPrimitive.Close

const DialogOverlay = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Overlay>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Overlay
    ref={ref}
    className={cn(
      'fixed inset-0 z-50 bg-black/60 backdrop-blur-sm data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0',
      className,
    )}
    {...props}
  />
))
DialogOverlay.displayName = DialogPrimitive.Overlay.displayName

/**
 * Notes what had focus as the dialog opens, so that closing can give it back.
 * The dialog library returns focus only to a DialogTrigger. Most dialogs here are opened by
 * state from an ordinary button and have no trigger, so without this focus is dropped on close.
 * It is placed before the dialog's own content so that it runs before a field inside takes focus.
 */
function Opener({ seen }: { seen: (had: Element | null) => () => void }) {
  // This child mounts once per opening. StrictMode may run the effect again after focus moves.
  const from = React.useRef<Element | null>(null)
  React.useLayoutEffect(() => {
    from.current ??= document.activeElement
    return seen(from.current)
  }, [seen])
  return null
}

const DialogContent = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content>
>(({ className, children, onCloseAutoFocus, ...props }, ref) => {
  const opener = React.useRef<{ from: Element | null; mounted: boolean } | null>(null)
  const seen = React.useCallback((had: Element | null) => {
    // A menu item is gone by the time the dialog closes. Its menu names the button that opened it.
    const menu = had?.closest('[role="menu"]')?.getAttribute('aria-labelledby')
    const opening = { from: (menu && document.getElementById(menu)) || had, mounted: true }
    opener.current = opening
    return () => { opening.mounted = false }
  }, [])
  return (
  <DialogPortal>
    <DialogOverlay />
    <DialogPrimitive.Content
      ref={ref}
      onCloseAutoFocus={(e) => {
        onCloseAutoFocus?.(e)
        // Radix defers this event. The same dialog may already have opened again.
        if (opener.current?.mounted) {
          e.preventDefault()
          return
        }
        const from = opener.current?.from
        opener.current = null
        // Give focus back to the control that opened the dialog, if it is still on the page.
        if (!e.defaultPrevented && from instanceof HTMLElement && from !== document.body && from.isConnected) {
          e.preventDefault()
          from.focus()
        }
      }}
      className={cn(
        'fixed left-[50%] top-[50%] z-50 translate-x-[-50%] translate-y-[-50%] w-[calc(100%-1.5rem)] max-h-[90dvh] overflow-y-auto max-w-lg rounded-dialog border border-border bg-panel text-text-primary p-4 sm:p-6 duration-200 data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95',
        className,
      )}
      {...props}
    >
      <Opener seen={seen} />
      {children}
      <DialogPrimitive.Close className="absolute right-2 top-2 p-2 rounded-sm opacity-75 hover:opacity-100 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring transition-opacity">
        <X className="h-4 w-4" />
        <span className="sr-only">Close</span>
      </DialogPrimitive.Close>
    </DialogPrimitive.Content>
  </DialogPortal>
  )
})
DialogContent.displayName = DialogPrimitive.Content.displayName

const DialogHeader = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn('flex flex-col space-y-1.5 pb-4', className)} {...props} />
)
DialogHeader.displayName = 'DialogHeader'

const DialogFooter = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn('flex flex-wrap justify-end gap-2 pt-4', className)} {...props} />
)
DialogFooter.displayName = 'DialogFooter'

const DialogTitle = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Title>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Title
    ref={ref}
    className={cn('text-base font-semibold', className)}
    {...props}
  />
))
DialogTitle.displayName = DialogPrimitive.Title.displayName

const DialogDescription = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Description>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Description
    ref={ref}
    className={cn('text-sm text-text-secondary', className)}
    {...props}
  />
))
DialogDescription.displayName = DialogPrimitive.Description.displayName

export {
  Dialog,
  DialogPortal,
  DialogOverlay,
  DialogClose,
  DialogTrigger,
  DialogContent,
  DialogHeader,
  DialogFooter,
  DialogTitle,
  DialogDescription,
}
