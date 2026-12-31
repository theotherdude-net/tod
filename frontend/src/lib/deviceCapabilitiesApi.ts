import { api } from './api'

export type Capability = {
  id: string
  state: 'supported' | 'unsupported' | 'unavailable' | 'unknown' | 'denied'
  // Null exactly when supported. Otherwise a sentence ready to show.
  reason: string | null
}
export type DeviceCapabilities = { provider: string; capabilities: Capability[] }

export const deviceCapabilitiesApi = {
  get: async (tenant: string, device: string) =>
    (await api.get<DeviceCapabilities>('/api/tenants/' + tenant + '/devices/' + device + '/capabilities')).data,
}

const find = (answer: DeviceCapabilities | undefined, id: string) =>
  Array.isArray(answer?.capabilities) ? answer.capabilities.find((c) => c.id === id) : undefined

/**
 * Whether to offer something. This is advice for menus: the server checks every action itself.
 * With no answer, or an answer that does not name the capability, the page offers what it did before.
 */
export const offered = (answer: DeviceCapabilities | undefined, id: string) => (find(answer, id)?.state ?? 'supported') === 'supported'

/** The server's sentence for why a capability is not offered, or null. */
export const whyNot = (answer: DeviceCapabilities | undefined, id: string) => find(answer, id)?.reason ?? null
