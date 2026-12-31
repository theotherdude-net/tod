import { createFileRoute } from '@tanstack/react-router'
import { AlertsPage, type AlertFilters } from '@/components/alerts/AlertsPage'
import { useUIStore } from '@/lib/store'

export const Route = createFileRoute('/_authenticated/alerts')({
  validateSearch: (s): AlertFilters => ({
    severity:
      typeof s.severity === 'string' && ['critical', 'warning', 'info'].includes(s.severity)
        ? s.severity
        : undefined,
    maintenance: s.maintenance === true || undefined,
    history: s.history === true || undefined,
    q: typeof s.q === 'string' ? s.q.trim().slice(0, 120) || undefined : undefined,
    acknowledged: typeof s.acknowledged === 'boolean' ? s.acknowledged : undefined,
    order:
      typeof s.order === 'string' && ['oldest', 'severity', 'device', 'upstream'].includes(s.order)
        ? s.order
        : undefined,
    device_id:
      typeof s.device_id === 'string' &&
      /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i.test(s.device_id)
        ? s.device_id
        : undefined,
  }),
  component: AlertRoute,
})

function AlertRoute() {
  const filters = Route.useSearch()
  const navigate = Route.useNavigate()
  const tenant = useUIStore((s) => s.selectedTenantId)
  return (
    <AlertsPage
      key={tenant + JSON.stringify(filters)}
      filters={filters}
      change={(patch) => void navigate({ search: { ...filters, ...patch } })}
    />
  )
}
