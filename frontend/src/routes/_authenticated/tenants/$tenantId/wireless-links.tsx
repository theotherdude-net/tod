import { createFileRoute } from '@tanstack/react-router'
import { WirelessPage } from '@/components/wireless/WirelessPage'

export const Route = createFileRoute('/_authenticated/tenants/$tenantId/wireless-links')({
  component: WirelessLinksPage,
})

function WirelessLinksPage() {
  const { tenantId } = Route.useParams()
  return <WirelessPage key={tenantId} tenantId={tenantId} />
}
