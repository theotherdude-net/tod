import { createFileRoute } from '@tanstack/react-router'
import { ReportsPage } from '@/components/reports/ReportsPage'
import { PageHeader } from '@/components/ui/page-header'
import { canWrite, isSuperAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'

export const Route = createFileRoute('/_authenticated/reports')({
  component: ReportsRoute,
})

function ReportsRoute() {
  const { user } = useAuth()
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  return (
    <>
      <PageHeader>Reports</PageHeader>
      <p className="mt-2 text-text-secondary">
        {!canWrite(user)
          ? 'You need at least operator permissions to generate reports.'
          : tenantId
            ? 'A file to keep, print or send.'
            : 'Select an organization in the header to view reports.'}
      </p>
      {canWrite(user) && tenantId && <ReportsPage key={tenantId} tenantId={tenantId} />}
    </>
  )
}
