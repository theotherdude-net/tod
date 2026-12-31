import { createFileRoute } from '@tanstack/react-router'
import { AuditLog } from '@/components/audit/AuditLog'
import { PageHeader } from '@/components/ui/page-header'
import { isOperator, isSuperAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'

export const Route = createFileRoute('/_authenticated/audit')({
  component: AuditPage,
})

function AuditPage() {
  const { user } = useAuth()
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  return (
    <>
      <PageHeader>Audit log</PageHeader>
      <p className="mt-2 text-text-secondary">
        {!isOperator(user)
          ? 'You need at least operator permissions to view the audit trail.'
          : tenantId
            ? 'Who did what, and when. Entries can’t be changed or deleted.'
            : 'Select an organization in the header to view audit logs.'}
      </p>
      {isOperator(user) && tenantId && <AuditLog key={tenantId} tenantId={tenantId} />}
    </>
  )
}
