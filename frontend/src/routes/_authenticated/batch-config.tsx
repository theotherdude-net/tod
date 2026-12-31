import { PageHeader } from '@/components/ui/page-header'
/**
 * Batch Configuration page route -- /_authenticated/batch-config
 *
 * Allows operators to apply the same configuration change to multiple
 * devices at once using a 3-step wizard. Requires at least operator role.
 *
 * Keep this URL-only until direct RouterOS edits support safe mode.
 */

import { createFileRoute } from '@tanstack/react-router'
import { Building2, AlertTriangle } from 'lucide-react'
import { useAuth, isSuperAdmin, canWrite } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { BatchConfigPanel } from '@/components/config/BatchConfigPanel'

export const Route = createFileRoute('/_authenticated/batch-config')({
  component: BatchConfigPage,
})

function BatchConfigPage() {
  const { user } = useAuth()
  const isSuper = isSuperAdmin(user)
  const { selectedTenantId } = useUIStore()

  const tenantId = isSuper ? (selectedTenantId ?? '') : (user?.tenant_id ?? '')

  // RBAC: require at least operator role
  if (!canWrite(user)) {
    return (
      <div className="w-full min-w-0 space-y-4">
        <PageHeader>Batch configuration</PageHeader>
        <div className="rounded-lg border border-border bg-panel p-8 text-center">
          <p className="text-sm text-text-muted">
            You need at least operator permissions to use batch configuration.
          </p>
        </div>
      </div>
    )
  }

  return (
    <div className="w-full min-w-0 space-y-4">

      {/* Title */}
      <PageHeader>Batch configuration</PageHeader>

      {/* Batch changes go through the config editor, which has no automatic
          rollback. Nobody should arrive here unaware of that. */}
      <div className="flex gap-2.5 rounded-lg border border-warning/50 bg-warning/10 p-3">
        <AlertTriangle className="h-4 w-4 flex-shrink-0 text-warning mt-0.5" />
        <div className="space-y-1">
          <p className="text-sm font-medium">
            Changes made here cannot be rolled back automatically
          </p>
          <p className="text-xs text-text-secondary">
            Back up first and try one device. TOD skips offline devices and pauses on
            drift or uncertain writes. Review the results before resuming. For changes that
            could cut off management access, use a safe-mode template instead.
          </p>
        </div>
      </div>

      {/* Panel */}
      {tenantId ? (
        <BatchConfigPanel key={tenantId} tenantId={tenantId} />
      ) : (
        <div className="rounded-lg border border-border bg-panel p-8 text-center space-y-2">
          <Building2 className="h-6 w-6 mx-auto text-text-muted" />
          <p className="text-sm text-text-muted">
            Select an organization in the header to get started.
          </p>
        </div>
      )}
    </div>
  )
}
