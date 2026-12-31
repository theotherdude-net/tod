import { createFileRoute } from '@tanstack/react-router'
import { IntegrationCenter } from '@/components/fleet/IntegrationCenter'

export const Route = createFileRoute('/_authenticated/integrations')({
  component: IntegrationCenter,
})
