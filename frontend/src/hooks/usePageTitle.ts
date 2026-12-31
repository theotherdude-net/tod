import { useEffect } from 'react'
import { useRouterState } from '@tanstack/react-router'

const ROUTE_TITLES: Record<string, string> = {
  '/': 'Overview',
  '/devices': 'Devices',
  '/alerts': 'Alerts',
  '/incidents': 'Incidents',
  '/alert-rules': 'Alert Rules',
  '/checks': 'Checks',
  '/audit': 'Audit Log',
  '/batch-config': 'Batch Config',
  '/bulk-commands': 'RouterOS Bulk Commands',
  '/certificates': 'Certificates',
  '/config-editor': 'Configuration',
  '/firmware': 'Firmware',
  '/integrations': 'Connected services',
  '/maintenance': 'Maintenance',
  '/map': 'Map',
  '/reports': 'Reports',
  '/settings': 'Settings',
  '/settings/credentials': 'Device credentials',
  '/settings/snmp-profiles': 'SNMP collection templates',
  '/settings/api-keys': 'TOD API keys',
  '/setup': 'Setup',
  '/templates': 'RouterOS Templates',
  '/tenants': 'Organizations',
  '/topology': 'Topology',
  '/transparency': 'Transparency',
  '/fleet-health': 'Fleet Health',
  '/system-health': 'System Health',
  '/vpn': 'VPN',

  '/about': 'About',
}

const DEVICE_ACTIONS: Record<string, string> = {
  add: 'Add device',
  adopt: 'Adopt devices',
  scan: 'Scan subnet',
}

export function pageTitle(path: string, search: string) {
  const params = new URLSearchParams(search)
  if (path === '/topology' && params.get('map') === 'true') return 'Topology map'
  if (ROUTE_TITLES[path]) return ROUTE_TITLES[path]
  const [section, , area, action] = path.split('/').filter(Boolean)
  if (section === 'tenants') {
    if (area === 'devices') return action ? DEVICE_ACTIONS[action] ?? 'Device details' : 'Inventory'
    if (area === 'sites') return 'Sites'
    if (area === 'incidents') return 'Incident'
    if (area === 'users') return 'Users & access'
    if (area === 'wireless-links') return 'Wireless links'
    return 'Organization'
  }
  if (section === 'devices') return 'Device details'
  return section ? section.charAt(0).toUpperCase() + section.slice(1).replace(/-/g, ' ') : 'Overview'
}

export function usePageTitle() {
  const title = useRouterState({
    select: ({ location }) => pageTitle(location.pathname, location.searchStr),
  })
  useEffect(() => {
    document.title = `${title} | TOD`
  }, [title])
}
