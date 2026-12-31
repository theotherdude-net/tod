const platforms: Record<string, string> = {
  routeros: 'MikroTik',
  unifi: 'UniFi',
  snmp: 'SNMP',
  proxmox: 'Proxmox VE',
}

export function selectedPlatform(search: { platform?: string; device_type?: string }) {
  return search.platform ?? platforms[search.device_type ?? '']
}
