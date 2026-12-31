import { NativeSelect } from '@/components/ui/native-select'
import { useEffect, useMemo } from 'react'
import { createFileRoute, Link, Navigate } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { metricsApi } from '@/lib/api'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { ShiftLog } from '@/components/operations/ShiftLog'
import { Scope } from '@/components/operations/Scope'
import { contact, tenantDevices } from '@/components/operations/data'

type View = 'map' | 'log' | 'scope'
export const Route = createFileRoute('/_authenticated/operations')({
  validateSearch: (search): { view: View; device?: string } => ({
    view: search.view === 'log' || search.view === 'scope' ? search.view : 'map',
    device: typeof search.device === 'string' ? search.device : undefined,
  }),
  component: Operations,
})

function Operations() {
  const search = Route.useSearch()
  const user = useAuth((s) => s.user)
  const selected = useUIStore((s) => s.selectedTenantId)
  const tenant = isSuperAdmin(user) ? selected : user?.tenant_id
  if (!tenant || !user)
    return <p>Select an organization in the header to open operations.</p>
  if (search.view === 'map')
    return <Navigate to="/topology" search={{ map: true, device: search.device }} replace />
  return (
    <>
      <nav className="mb-3 flex gap-4 text-sm text-accent">
        <Link to="/topology" search={{ map: true, device: search.device }}>
          Topology
        </Link>
        {(['log', 'scope'] as const).map((view, i) => (
          <Link
            key={view}
            to="/operations"
            search={(prev) => ({ ...prev, view })}
            activeProps={{ className: 'font-semibold underline' }}
          >
            {['Device events', 'Signal history'][i]}
          </Link>
        ))}
      </nav>
      <Workspace key={user.id + tenant} user={user.id} tenant={tenant} />
    </>
  )
}

function Workspace({ user, tenant }: { user: string; tenant: string }) {
  const { view, device } = Route.useSearch()
  const navigate = Route.useNavigate()
  const fleet = useQuery({
    queryKey: ['operations', user, tenant, 'fleet'],
    queryFn: () => metricsApi.inventory(tenant),
    refetchInterval: 30_000,
  })
  const devices = useMemo(() => tenantDevices(fleet.data ?? [], tenant), [fleet.data, tenant])
  const current = devices.find((d) => d.id === device) ?? devices[0]
  useEffect(() => {
    if (current && current.id !== device) {
      void navigate({ search: { view, device: current.id }, replace: true })
    }
  }, [current, device, navigate, view])
  if (fleet.isPending) return <p role="status">Loading devices…</p>
  if (fleet.isError)
    return (
      <p role="alert">
        Fleet unavailable.{' '}
        <button className="underline" onClick={() => void fleet.refetch()}>
          Retry
        </button>
      </p>
    )
  if (!devices.length) return <p>No devices in this organization.</p>
  const select = (id: string) => {
    if (devices.some((d) => d.id === id))
      void navigate({ search: { view, device: id }, replace: true })
  }

  return (
    <div className="w-full min-w-0 space-y-4">
      <div className="flex items-center gap-2 flex-wrap">
        <strong>{current.tenant_name}</strong>
        <ChevronRight size={14} />
        <NativeSelect
          className="border rounded-md bg-panel py-1.5 px-2 max-w-full"
          aria-label="Device"
          value={current.id}
          onChange={(e) => select(e.target.value)}
        >
          {devices.map((d) => (
            <option key={d.id} value={d.id}>
              {d.hostname} · {d.ip_address}
            </option>
          ))}
        </NativeSelect>
        <span className="ml-auto text-xs text-text-muted font-mono">
          Fleet updated {contact(new Date(fleet.dataUpdatedAt).toISOString())}
        </span>
      </div>
      {view === 'log' ? (
        <ShiftLog key={current.id} device={current} user={user} />
      ) : (
        <Scope key={current.id} device={current} user={user} />
      )}
    </div>
  )
}
