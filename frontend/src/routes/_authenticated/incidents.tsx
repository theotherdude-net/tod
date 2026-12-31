import { createFileRoute } from '@tanstack/react-router'
import { IncidentList } from '@/components/incidents/IncidentList'

export const Route = createFileRoute('/_authenticated/incidents')({
  component: IncidentList,
})
