import { createFileRoute, Link, useNavigate } from '@tanstack/react-router'
import { useState, useEffect } from 'react'
import { Plus, Wand2 } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { z } from 'zod'
import { PageHeader } from '@/components/ui/page-header'
import { tenantsApi } from '@/lib/api'
import { useAuth, canWrite, isTenantAdmin } from '@/lib/auth'
import { Button } from '@/components/ui/button'
import { FleetTable } from '@/components/fleet/FleetTable'
import { selectedPlatform } from '@/lib/devicePlatform'
import { DeviceFilters } from '@/components/fleet/DeviceFilters'
import { IntegrationPreview } from '@/components/fleet/IntegrationPreview'
import { AddDeviceForm } from '@/components/fleet/AddDeviceForm'

const searchSchema = z.object({
  search: z.string().optional(),
  status: z.string().optional(),
  device_type: z.string().optional(),
  platform: z.string().optional(),
  site: z.string().optional(),
  issues: z.boolean().optional(),
  sort_by: z.string().optional(),
  sort_dir: z.enum(['asc', 'desc']).optional(),
  page: z.number().int().positive().optional(),
  page_size: z.number().int().positive().optional(),
  add: z.string().optional(),
})

export const Route = createFileRoute('/_authenticated/tenants/$tenantId/devices/')({
  validateSearch: searchSchema,
  component: DevicesPage,
})

function DevicesPage() {
  const { tenantId } = Route.useParams()
  const search = Route.useSearch()
  const { user } = useAuth()
  const navigate = useNavigate()
  const [addOpen, setAddOpen] = useState(search.add === 'true')

  // Open dialog when ?add=true is set (e.g. from empty state button)
  useEffect(() => {
    if (search.add === 'true') {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setAddOpen(true)
      // Clear the search param so it doesn't re-open on navigation
      void navigate({
        to: '/tenants/$tenantId/devices',
        params: { tenantId },
        search: { ...search, add: undefined },
        replace: true,
      })
    }
  }, [search, navigate, tenantId])

  const { data: tenant } = useQuery({
    queryKey: ['tenants', tenantId],
    queryFn: () => tenantsApi.get(tenantId),
  })

  return (
    <div className="space-y-3">
      <PageHeader
        description={tenant?.name}
        actions={
          <nav aria-label="Device view" className="device-views">
            <Link
              to="/devices"
              state={{ directory: { term: search.search, site: search.site } }}
              search={{
                group: selectedPlatform(search),
                status: search.status,
                issues: search.issues,
              }}
            >
              List
            </Link>
            <span aria-current="page">Table</span>
          </nav>
        }
      >
        Devices
      </PageHeader>

      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <DeviceFilters tenantId={tenantId} />
        {canWrite(user) && (
          <div className="flex flex-wrap items-center gap-2">
            {isTenantAdmin(user) && <IntegrationPreview key={tenantId} tenantId={tenantId} />}
            <Link to="/tenants/$tenantId/devices/adopt" params={{ tenantId }}>
              <Button variant="outline" size="sm">
                <Wand2 className="h-3.5 w-3.5" />
                Adopt Devices
              </Button>
            </Link>
            <Button size="sm" onClick={() => setAddOpen(true)}>
              <Plus className="h-3.5 w-3.5" />
              Add Device
            </Button>
          </div>
        )}
      </div>

      <FleetTable
        tenantId={tenantId}
        search={search.search}
        status={search.status}
        deviceType={search.device_type}
        platform={search.platform}
        site={search.site}
        issues={search.issues}
        sortBy={search.sort_by}
        sortDir={search.sort_dir}
        page={search.page}
        pageSize={search.page_size}
      />

      <AddDeviceForm tenantId={tenantId} open={addOpen} onClose={() => setAddOpen(false)} />
    </div>
  )
}
