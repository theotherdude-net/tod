import { createFileRoute } from '@tanstack/react-router'
import { OrganizationPage } from '@/components/tenants/OrganizationPage'

export const Route = createFileRoute('/_authenticated/tenants/$tenantId/')({
  component: Organization,
})

function Organization() {
  const { tenantId } = Route.useParams()
  return <OrganizationPage key={tenantId} tenantId={tenantId} />
}
