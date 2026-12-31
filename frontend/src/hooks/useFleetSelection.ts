import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useAuth } from '@/lib/auth'

// Transient and scoped to this signed-in operator and organization.
export function useFleetSelection(tenant?: string | null) {
  const { user } = useAuth()
  const client = useQueryClient()
  const queryKey = ['fleet-selection', user?.id, tenant]
  const { data: ids } = useQuery({
    queryKey,
    enabled: false,
    queryFn: () => new Set<string>(),
    initialData: () => new Set<string>(),
  })
  function select(next: Set<string>) {
    client.setQueryData(queryKey, next)
  }
  function toggle(id: string) {
    const next = new Set(ids)
    if (ids.has(id)) next.delete(id)
    else next.add(id)
    select(next)
  }
  return { ids, select, toggle }
}
