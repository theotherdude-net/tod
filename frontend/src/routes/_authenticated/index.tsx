import { useEffect } from 'react'
import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { FleetHome } from '@/components/fleet/Workspace'
import { CardGridSkeleton } from '@/components/ui/page-skeleton'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { tenantsApi } from '@/lib/api'

export const Route = createFileRoute('/_authenticated/')({
  validateSearch: (s): { device?: string } => ({
    device: typeof s.device === 'string' ? s.device : undefined,
  }),
  component: FleetDashboardPage,
})

function FleetDashboardPage() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const { device } = Route.useSearch()

  // Only check for super_admin -- regular users always have a tenant
  const shouldCheck = isSuperAdmin(user)

  const { data: tenants, isFetching, isSuccess } = useQuery({
    queryKey: ['tenants'],
    queryFn: tenantsApi.list,
    enabled: shouldCheck,
  })

  // Setup invalidates the cached empty list after creating the first organization.
  // Wait for that read to finish before deciding to send the operator back.
  const hasOrganization = tenants?.some((t) => t.id !== '00000000-0000-0000-0000-000000000000')
  const needsSetup = shouldCheck && isSuccess && !isFetching && !hasOrganization

  useEffect(() => {
    if (needsSetup) void navigate({ to: '/setup' })
  }, [needsSetup, navigate])

  if (shouldCheck && !hasOrganization && (isFetching || needsSetup)) {
    return <CardGridSkeleton />
  }

  return (
    <FleetHome mode="overview" incident={device} />
  )
}
