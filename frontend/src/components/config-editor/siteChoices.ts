import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
const timeout = 150000
type Option = { id: string; name: string }
export const titles: Record<string, string> = {
  'source.zoneId': 'Source zone',
  'destination.zoneId': 'Destination zone',
  zoneId: 'Firewall zone',
  'source.network': 'Source network',
  'destination.network': 'Destination network',
  network: 'Wi-Fi network',
  'source.ports': 'Source ports',
  'destination.ports': 'Destination ports',
  'source.domains': 'Source domains',
  'destination.domains': 'Destination domains',
  ports: 'Destination ports',
  states: 'Connection states',
  ipVersion: 'IP version',
  protocol: 'Protocol',
  name: 'Name',
  vlanId: 'VLAN ID',
  address: 'IPv4 or IPv6 address',
  blackout: 'Wi-Fi off schedule',
}
export function useOptions(url: string) {
  const base = url.slice(0, url.indexOf('/settings/') + 10)
  const kind = url.slice(base.length).split('/')[0]
  function useItems(section: string, enabled: boolean) {
    return (
      useQuery({
        queryKey: ['site-list', base + section],
        queryFn: async () => (await api.get<Option[]>(base + section, { timeout })).data,
        enabled,
        retry: false,
        refetchOnWindowFocus: false,
      }).data ?? []
    )
  }
  const networks = useItems('networks', ['wifi', 'firewall', 'acl'].includes(kind))
  const zones = useItems('zones', ['networks', 'firewall'].includes(kind))
  return { networks, zones, kind }
}
export type Options = ReturnType<typeof useOptions>
export function readable(v: string | number | boolean, options: Options) {
  return [...options.networks, ...options.zones].find((i) => i.id === v)?.name ?? String(v)
}
