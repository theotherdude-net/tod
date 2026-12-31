import { createFileRoute } from '@tanstack/react-router'
import { SiteDetail } from '@/components/sites/SiteDetail'

export const Route = createFileRoute('/_authenticated/tenants/$tenantId/sites/$siteId')({
  component: SiteDetailPage,
})

function SiteDetailPage() {
  const { tenantId, siteId } = Route.useParams()
  return <SiteDetail key={siteId} tenantId={tenantId} siteId={siteId} />
}
