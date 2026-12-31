import { createFileRoute } from '@tanstack/react-router'
import { PageHeader } from '@/components/ui/page-header'
import { BulkCommands } from '@/components/operations/BulkCommands'
import { canWrite, isSuperAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'

export const Route = createFileRoute('/_authenticated/bulk-commands')({
  component: BulkCommandsPage,
})

function BulkCommandsPage() {
  const { user } = useAuth()
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  return (
    <>
      <PageHeader>Bulk commands</PageHeader>
      <p className="mb-6 mt-2 text-text-secondary">
        {!canWrite(user)
          ? 'You need at least operator permissions to use bulk commands.'
          : tenantId
            ? 'Run one RouterOS command on many routers. You review the run before anything is sent.'
            : 'Select an organization in the header to run commands on RouterOS devices.'}
      </p>
      {canWrite(user) && tenantId && <BulkCommands key={tenantId} tenantId={tenantId} />}
    </>
  )
}
