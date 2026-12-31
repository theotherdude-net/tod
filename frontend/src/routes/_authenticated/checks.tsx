import { createFileRoute } from '@tanstack/react-router'
import { ChecksPage } from '@/components/checks/ChecksPage'

export const Route = createFileRoute('/_authenticated/checks')({
  component: ChecksPage,
})
