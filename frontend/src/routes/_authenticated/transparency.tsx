import { createFileRoute } from '@tanstack/react-router'
import { CredentialLog } from '@/components/transparency/CredentialLog'
import { PageHeader } from '@/components/ui/page-header'
import { isTenantAdmin, isSuperAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'

export const Route = createFileRoute('/_authenticated/transparency')({
  component: TransparencyPage,
})

function TransparencyPage() {
  const { user } = useAuth()
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  return (
    <>
      <PageHeader>Transparency</PageHeader>
      <p className="mt-2 text-text-secondary">
        {!isTenantAdmin(user)
          ? 'You need admin permissions to view the transparency dashboard.'
          : tenantId
            ? 'Each time TOD used the sign-in of one of your devices.'
            : 'Select an organization in the header to view transparency logs.'}
      </p>
      {isTenantAdmin(user) && tenantId && <CredentialLog key={tenantId} tenantId={tenantId} />}
    </>
  )
}
