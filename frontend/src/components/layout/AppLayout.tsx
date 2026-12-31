import { timeZone } from '@/lib/utils'
import { type ReactNode } from 'react'
import { useRouterState } from '@tanstack/react-router'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { useAlertCount } from '@/hooks/useAlertCount'
import { ConfirmationHost } from '@/components/ui/ConfirmationHost'
import { TopBar } from './TopBar'
import { PlaceTabs } from './PlaceTabs'
import { LicenseBanner } from './LicenseBanner'
import { ShortcutsDialog } from './ShortcutsDialog'
import { CommandPalette } from '@/components/command-palette/CommandPalette'
import { Toaster } from '@/components/ui/toast'
import '../fleet/workspace.css'

interface AppLayoutProps {
  children: ReactNode
}

// Pages that draw a canvas or a wide editor use the whole window.
const WIDE = /^\/(topology|map)(\/|$)/

export function AppLayout({ children }: AppLayoutProps) {
  const user = useAuth(state => state.user)
  const path = useRouterState({ select: s => s.location.pathname })
  const selected = useUIStore(state => state.selectedTenantId)
  const { data, isError } = useAlertCount(isSuperAdmin(user) ? selected : user?.tenant_id)
  const color = data?.worst === 'critical' ? 'text-error' : data?.worst === 'info' ? 'text-info' : 'text-warning'
  const alertBadge = isError || data?.total ? (
    <span className={`text-xs font-semibold tabular-nums ${color}`}
      aria-label={isError ? 'Alert count unavailable' : data?.total + ' unacknowledged'}>
      {isError ? '?' : data?.total}
    </span>
  ) : null
  return (
    <div className="flex flex-col overflow-hidden bg-background h-dvh">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:top-4 focus:left-4 focus:z-50 focus:bg-accent focus:text-primary-foreground focus:px-4 focus:py-2 focus:rounded-md focus:text-sm focus:font-medium"
      >
        Skip to main content
      </a>
      <TopBar alertBadge={alertBadge} />
      <LicenseBanner />
      <main id="main-content" tabIndex={-1} className="shell-main flex-1 min-h-0 overflow-auto">
        <div className={WIDE.test(path) ? 'shell-page wide' : 'shell-page'}>
          <PlaceTabs alertBadge={alertBadge} />
          {children}
          <p className="shell-zone">Times are in {timeZone.replaceAll('_', ' ')}</p>
        </div>
      </main>
      <Toaster />
      <ConfirmationHost />
      <CommandPalette />
      <ShortcutsDialog />
    </div>
  )
}
