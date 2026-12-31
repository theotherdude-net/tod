import { createFileRoute, Link } from '@tanstack/react-router'
import { ChevronRight } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { tenantsApi } from '@/lib/api'
import { UserList } from '@/components/users/UserList'

export const Route = createFileRoute('/_authenticated/tenants/$tenantId/users')({
  component: UsersPage,
})

function UsersPage() {
  const { tenantId } = Route.useParams()

  const { data: tenant } = useQuery({
    queryKey: ['tenants', tenantId],
    queryFn: () => tenantsApi.get(tenantId),
  })

  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-4 flex flex-wrap items-center gap-1 text-xs text-text-muted">
        <Link to="/tenants" className="hover:text-text-secondary transition-colors">
          Organizations
        </Link>
        <ChevronRight className="h-3 w-3" />
        <Link
          to="/tenants/$tenantId"
          params={{ tenantId }}
          className="hover:text-text-secondary transition-colors"
        >
          {tenant?.name ?? 'Organization'}
        </Link>
        <ChevronRight className="h-3 w-3" />
        <span aria-current="page" className="text-text-secondary">Users &amp; access</span>
      </nav>

      <UserList key={tenantId} tenantId={tenantId} />
    </>
  )
}
