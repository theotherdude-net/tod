import { api } from './api'

export type SourceHealth = {
  source: 'syslog' | 'trap' | 'flow'
  state: 'not_configured' | 'listening' | 'receiving'
  bindings: number
  last_event: string | null
  events_today: number
  events_yesterday: number
  dropped_24h: number
  storage_bytes: number
  storage_limit: number
  retention_days: number
}
export type Gap = {
  source: 'syslog' | 'trap' | 'flow'
  from: string
  to: string | null
  dropped: number | null
  reason: string
  // An exporter's loss names its device. The organization's loss belongs to no one device.
  scope?: 'exporter' | 'organization'
  device_id?: string | null
}
export type Sources = {
  items: SourceHealth[]
  gaps: Gap[]
  collector_enabled: boolean
  collector_seen: string | null
  as_of: string
}
export type Unmatched = {
  items: { address: string; listener: string; reason: string; count: number; last_seen: string }[]
  bindings: { id: string; tenant_id: string; device_id: string; listener: string; address: string }[]
}
export type StoredEvent = {
  id: string
  received_at: string
  device_id: string | null
  site_id: string | null
  source: 'syslog' | 'trap'
  match: 'agent' | 'vpn' | 'bound'
  device_time: string | null
  device_time_text: string | null
  drift_seconds: number | null
  severity: number | null
  facility: number | null
  program: string | null
  message: string
  truncated: boolean
  // Syslog carries sender fields here. Traps carry their OID and variables.
  attributes: { trap_oid?: string; varbind_count?: number; varbinds?: [string, string, string][] }
  source_address: string
  oid_names?: Record<string, string>
}
export type EventFilter = {
  from: string
  device_id?: string
  source?: string
  severity_max?: number
  text?: string
  cursor?: string
  limit?: number
}
// One request examines a bounded number of rows. While `next` is set, older rows have
// not been examined, even when `items` is short or empty. `searched_to` is how far it got.
export type EventPage = { items: StoredEvent[]; next: string | null; searched_to: string; as_of: string }

const base = (tenant: string) => '/api/tenants/' + tenant + '/telemetry'

export const telemetryApi = {
  // With a device, the answer holds that device's loss and the organization's, not other devices'.
  sources: async (tenant: string, device?: string) =>
    (await (device
      ? api.get<Sources>(base(tenant) + '/sources', { params: { device_id: device } })
      : api.get<Sources>(base(tenant) + '/sources'))
    ).data,
  events: async (tenant: string, params: EventFilter, signal?: AbortSignal) =>
    (await api.get<EventPage>(base(tenant) + '/events', { params, signal })).data,
  retain: (tenant: string, source: string, days: number, confirm: boolean) =>
    api.put(base(tenant) + '/retention/' + source, { days, confirm }),
  unmatched: async (tenant: string) =>
    (await api.get<Unmatched>('/api/telemetry/unmatched', { params: { tenant_id: tenant } })).data,
  bind: (body: { tenant_id: string; device_id: string; listener: string; address: string }) =>
    api.post('/api/telemetry/bindings', body),
  unbind: (id: string) => api.delete('/api/telemetry/bindings/' + id),
}

/** Loss to show beside one device: its own and the organization's, never another device's. */
export const lossFor = (gaps: Gap[], device: string) =>
  gaps.filter((g) => g.scope !== 'exporter' || g.device_id === device)
