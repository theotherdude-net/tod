import { createFileRoute } from '@tanstack/react-router'
import { MaintenanceList } from '@/components/maintenance/MaintenanceList'
import { PageHeader } from '@/components/ui/page-header'
import { canWrite, isSuperAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'

export const Route = createFileRoute('/_authenticated/maintenance')({
  component: MaintenancePage,
})

function MaintenancePage() {
  const { user } = useAuth()
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  return (
    <>
      <PageHeader>Maintenance</PageHeader>
      <p className="mt-2 text-text-secondary">
        {!canWrite(user)
          ? 'You need at least operator permissions to manage maintenance windows.'
          : tenantId
            ? 'Hold alerts while you work on devices.'
            : 'Select an organization in the header to view maintenance windows.'}
      </p>
      {canWrite(user) && tenantId && <MaintenanceList key={tenantId} tenantId={tenantId} />}
    </>
  )
}
