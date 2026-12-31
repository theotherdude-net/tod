import { devicesApi, type DeviceResponse } from './api'

export async function deviceTargets(tenant: string, signal: AbortSignal, type?: string, site?: string) {
  const targets: DeviceResponse[] = []
  for (let page = 1; ; page++) {
    signal.throwIfAborted()
    const result = await devicesApi.list(tenant, {
      page,
      page_size: 100,
      device_type: type,
      ...(site && { site_id: site }),
      sort_by: 'hostname',
    })
    targets.push(...result.items)
    if (targets.length >= result.total) break
    if (!result.items.length) throw new Error('Incomplete device list')
  }
  if (new Set(targets.map(d => d.id)).size !== targets.length) throw new Error('Inventory changed. Reload targets.')
  return targets
}

export async function routerTargets(tenant: string, signal: AbortSignal) {
  const targets = await deviceTargets(tenant, signal, 'routeros')
  return targets.filter((d) => d.device_type === 'routeros')
}
