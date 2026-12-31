import type { QueryClient } from '@tanstack/react-query'

export function refreshMaintenance(client: QueryClient, tenant: string) {
  for (const key of [
    'maintenance-windows', 'alerts', 'alert-active-count', 'workspace-active',
    'workspace', 'device-alerts', 'devices', 'device', 'sites', 'workspace-recent', 'upgrade-windows',
  ]) {
    void client.invalidateQueries({ queryKey: [key, tenant] })
  }
}
