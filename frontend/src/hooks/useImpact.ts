import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'

export type Impact = {
  id: string
  name: string
  count: number
  affected: { id: string; name: string }[]
}
export const bulkUrl = (tenant: string) => `/api/tenants/${tenant}/bulk`

export function useImpact(tenant: string, ids: string[], enabled: boolean) {
  return useQuery({
    queryKey: ['gateway-impact', tenant, ids],
    queryFn: () => api.post<Impact[]>(bulkUrl(tenant) + '/impact', { ids }).then((r) => r.data),
    enabled: enabled && ids.length > 0,
    retry: false,
  })
}
