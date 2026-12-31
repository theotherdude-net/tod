import { createFileRoute, useLocation } from '@tanstack/react-router'
import { FleetHome } from '@/components/fleet/Workspace'

import type { WorkspaceOptions } from '@/lib/api'

declare module '@tanstack/react-router' {
  interface HistoryState {
    directory?: Pick<WorkspaceOptions, 'term' | 'site' | 'page' | 'children'>
  }
}

export const Route = createFileRoute('/_authenticated/devices')({
  validateSearch: (s): { device?: string; group?: string; issues?: boolean; status?: string } => ({
    device: typeof s.device === 'string' ? s.device : undefined,
    group: typeof s.group === 'string' ? s.group : undefined,
    status: typeof s.status === 'string' ? s.status : undefined,
    issues: s.issues === true || undefined,
  }),
  component: Devices,
})
function Devices() {
  const { device, group, issues, status } = Route.useSearch()
  const navigate = Route.useNavigate()
  const saved = useLocation({ select: (location) => location.state.directory })
  return (
    <FleetHome
      mode="devices"
      {...saved}
      focus={device}
      group={group}
      issues={issues}
      status={status}
      onOptions={(next, replace) => {
        const { term, site, page, children } = next
        void navigate({
          search: { device: next.focus, group: next.group, issues: next.issues, status: next.status },
          state: { directory: { term, site, page, children } },
          replace,
          resetScroll: false,
        })
      }}
    />
  )
}
