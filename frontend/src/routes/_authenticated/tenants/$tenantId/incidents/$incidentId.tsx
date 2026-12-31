import { createFileRoute } from '@tanstack/react-router'
import { IncidentPage } from '@/components/incidents/IncidentPage'

export const Route = createFileRoute('/_authenticated/tenants/$tenantId/incidents/$incidentId')({
  component: Incident,
})

function Incident() {
  const { tenantId, incidentId } = Route.useParams()
  return <IncidentPage key={incidentId} tenantId={tenantId} incidentId={incidentId} />
}
