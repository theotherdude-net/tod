/**
 * Topology page route -- /_authenticated/topology
 *
 * Renders a full-height reactflow network topology map for the user's tenant.
 * Uses the organization selector in the header for tenant context.
 */

import { PageHeader } from '@/components/ui/page-header'
import { FleetHome } from '@/components/fleet/Workspace'
import { Link } from '@tanstack/react-router'
import { useState } from 'react'
import { DudeMaps } from '@/components/network/DudeMaps'
import { createFileRoute } from '@tanstack/react-router'
import { Building2 } from 'lucide-react'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { TopologyMap } from '@/components/network/TopologyMap'

export const Route = createFileRoute('/_authenticated/topology')({
  validateSearch: (s): { map?: boolean; device?: string } => ({
    map: s.map === true || undefined,
    device: typeof s.device === 'string' ? s.device : undefined,
  }),
  component: TopologyPage,
})

function TopologyPage() {
  const { map, device } = Route.useSearch()
  if (!map) return <FleetHome mode="network" focus={device} />
  return <FullMap />
}
function FullMap() {
  const [imported, setImported] = useState(false)
  const { user } = useAuth()
  const isSuper = isSuperAdmin(user)

  const { selectedTenantId } = useUIStore()

  const tenantId = isSuper ? (selectedTenantId ?? '') : (user?.tenant_id ?? '')

  return (
    <div className="flex h-[calc(100dvh-15rem)] min-h-[430px] flex-col gap-4 lg:h-[calc(100dvh-12rem)]">
      <div className="ws-line">
        <PageHeader>{imported ? 'The Dude maps' : 'Topology map'}</PageHeader>
        <div className="ws-links">
          <Link to="/topology">Topology list</Link>
          {tenantId && (
            <button type="button" onClick={() => setImported(!imported)}>
              {imported ? 'Topology map' : 'The Dude maps'}
            </button>
          )}
        </div>
      </div>

      <div className="flex-1 min-h-0 rounded-lg border border-border bg-panel overflow-hidden">
        {tenantId ? (
          imported ? (
            <DudeMaps key={tenantId} tenant={tenantId} />
          ) : (
            <TopologyMap tenantId={tenantId} />
          )
        ) : (
          <div className="flex flex-col items-center justify-center h-full">
            <Building2 className="h-8 w-8 text-text-muted mb-3" />
            <p className="text-sm text-text-muted">
              Select an organization in the header to view the network topology.
            </p>
          </div>
        )}
      </div>
    </div>
  )
}
