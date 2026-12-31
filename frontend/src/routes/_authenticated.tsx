import { useCallback, useEffect, useMemo } from 'react'
import { createFileRoute, Outlet, redirect, useNavigate, useRouterState } from '@tanstack/react-router'
import { useQueryClient } from '@tanstack/react-query'
// toast import removed — alert toasts were noisy at fleet scale
import { useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { useEventStream, type SSEEvent } from '@/hooks/useEventStream'
import { usePageTitle } from '@/hooks/usePageTitle'
import { useSequenceShortcut } from '@/hooks/useShortcut'
import { EventStreamProvider } from '@/contexts/EventStreamContext'
import { fleetRefresh } from '@/lib/fleetRefresh'
import { AppLayout } from '@/components/layout/AppLayout'
import { LoadingText } from '@/components/ui/skeleton'
import { ErrorBoundary } from '@/components/ui/error-boundary'

export const Route = createFileRoute('/_authenticated')({
  beforeLoad: () => {
    const { isAuthenticated } = useAuth.getState()
    if (!isAuthenticated) {
      throw redirect({ to: '/login' })
    }
  },
  component: AuthenticatedLayout,
})

function AuthenticatedLayout() {
  const { isAuthenticated, isLoading, user } = useAuth()
  const routerState = useRouterState()
  const pageKey = routerState.location.pathname
  const queryClient = useQueryClient()
  const nav = useNavigate()

  // Stay blank while the router resolves sign-in. Rendering Navigate here
  // resubmits on every transition update while this layout is still mounted.
  useEffect(() => {
    if (!isLoading && !isAuthenticated) void nav({ to: '/login', replace: true })
  }, [isLoading, isAuthenticated, nav])

  usePageTitle()

  const isSuperAdmin = user?.role === 'super_admin'
  const selectedTenantId = useUIStore((s) => s.selectedTenantId)

  // For regular users, use their tenant_id. For super_admin, use selectedTenantId.
  const effectiveTenantId = isSuperAdmin ? selectedTenantId : (user?.tenant_id ?? null)

  const fleet = useMemo(
    () => fleetRefresh(queryClient, effectiveTenantId),
    [queryClient, effectiveTenantId],
  )
  useEffect(() => () => fleet.cancel(), [fleet])

  const onEvent = useCallback(
    (event: SSEEvent) => {
      switch (event.type) {
        // ── Device status changes (RT-02) ─────────────────────────────────
        case 'device_status': {
          fleet.enqueue(event.data as { device_id: string; status: string; tenant_id?: string })
          break
        }

        // ── Alert fired (RT-03) ───────────────────────────────────────────
        case 'alert_fired':
        case 'alert_resolved': {
          // The dashboard, Active tab and sidebar use separate caches.
          void queryClient.invalidateQueries({ queryKey: ['alerts'] })
          void queryClient.invalidateQueries({ queryKey: ['alert-active-count'] })
          void queryClient.invalidateQueries({ queryKey: ['dashboard-events'] })
          void queryClient.invalidateQueries({ queryKey: ['active-alerts'] })
          void queryClient.invalidateQueries({ queryKey: ['alert-events'] })
          void queryClient.invalidateQueries({ queryKey: ['dashboard-alerts'] })
          break
        }

        // ── Config push progress (RT-04) ──────────────────────────────────
        case 'config_push': {
          const { device_id, stage, message } = event.data as {
            device_id: string
            stage: string
            message?: string
          }
          window.dispatchEvent(
            new CustomEvent('config-push-progress', {
              detail: { device_id, stage, message },
            }),
          )
          // On terminal states, invalidate config backup queries
          if (['committed', 'reverted', 'failed'].includes(stage)) {
            void queryClient.invalidateQueries({
              queryKey: ['config-backups', device_id],
            })
          }
          break
        }

        // ── Firmware upgrade progress (RT-05) ─────────────────────────────
        case 'firmware_progress': {
          const { job_id, device_id, stage, message, target_version } = event.data as {
            job_id?: string
            device_id?: string
            stage: string
            message?: string
            target_version?: string
          }
          window.dispatchEvent(
            new CustomEvent('firmware-progress', {
              detail: { job_id, device_id, stage, message, target_version },
            }),
          )
          // Invalidate firmware job queries so polling-based components also update
          if (job_id) {
            void queryClient.invalidateQueries({
              queryKey: ['upgrade-job'],
            })
          }
          if (['completed', 'failed'].includes(stage)) {
            void queryClient.invalidateQueries({ queryKey: ['firmware-overview'] })
            void queryClient.invalidateQueries({ queryKey: ['upgrade-jobs'] })
          }
          break
        }

      }
    },
    [queryClient, fleet],
  )

  // Only connect SSE when authenticated and we have a tenant context
  const sseEnabled = isAuthenticated && !isLoading
  const { connectionState, lastConnectedAt, reconnect } = useEventStream(
    sseEnabled ? effectiveTenantId : null,
    onEvent,
  )

  // ── Global navigation shortcuts (g + key) ──────────────────────────────────
  const shortcutsEnabled = isAuthenticated && !isLoading
  useSequenceShortcut(['g', 'd'], () => void nav({ to: '/' }), shortcutsEnabled)
  useSequenceShortcut(['g', 'v'], () => void nav({ to: '/devices' }), shortcutsEnabled)
  useSequenceShortcut(['g', 'a'], () => void nav({ to: '/alerts' }), shortcutsEnabled)
  useSequenceShortcut(['g', 't'], () => void nav({ to: '/topology' }), shortcutsEnabled)
  useSequenceShortcut(['g', 'f'], () => void nav({ to: '/firmware' }), shortcutsEnabled)

  if (isLoading) {
    return (
      <div className="flex items-center justify-center min-h-screen bg-background">
        <LoadingText />
      </div>
    )
  }

  if (!isAuthenticated) return null

  // Hide sidebar/header during setup wizard for a focused experience
  const isSetup = pageKey === '/setup'

  return (
    <EventStreamProvider
      connectionState={connectionState}
      lastConnectedAt={lastConnectedAt}
      reconnect={reconnect}
    >
      <ErrorBoundary>
        {isSetup ? (
          <Outlet />
        ) : (
          <AppLayout data-app-scope="fleet">
            <ErrorBoundary key={pageKey + (pageKey.startsWith('/tenants/') ? '' : effectiveTenantId ?? '')}><Outlet /></ErrorBoundary>
          </AppLayout>
        )}
      </ErrorBoundary>
    </EventStreamProvider>
  )
}
