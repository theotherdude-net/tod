import { useQuery } from '@tanstack/react-query'
import { deviceTargets } from '@/lib/routerTargets'

/** Every device of a site. The server gives at most 100 at a time. */
export function useSiteDevices(tenantId: string, siteId: string) {
  return useQuery({
    queryKey: ['site-devices', tenantId, siteId],
    queryFn: ({ signal }) => deviceTargets(tenantId, signal, undefined, siteId),
    refetchInterval: 60000,
    retry: false,
  })
}
