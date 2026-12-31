import { useQuery } from '@tanstack/react-query'
import { alertsApi } from '@/lib/alertsApi'

export function useAlertCount(tenant?: string | null) {
  return useQuery({
    queryKey: ['alert-active-count', tenant, 'unacknowledged'],
    queryFn: () =>
      alertsApi.getAlerts(tenant!, {
        status: 'firing',
        acknowledged: false,
        per_page: 1,
        order: 'severity',
      }),
    select: (result) => ({ total: result.total, worst: result.items[0]?.severity }),
    enabled: !!tenant,
    refetchInterval: 30_000,
  })
}
