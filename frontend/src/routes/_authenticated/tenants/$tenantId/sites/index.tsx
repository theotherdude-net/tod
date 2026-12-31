import { createFileRoute } from '@tanstack/react-router'
import { SiteList } from '@/components/sites/SiteList'

export const Route = createFileRoute('/_authenticated/tenants/$tenantId/sites/')({
  component: SitesPage,
})

function SitesPage() {
  const { tenantId } = Route.useParams()
  return <SiteList key={tenantId} tenantId={tenantId} />
}
