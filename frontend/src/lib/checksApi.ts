import { api } from './api'

export const KINDS = ['ping', 'traceroute', 'dns', 'http', 'tcp', 'certificate'] as const
export type Kind = (typeof KINDS)[number]
export type Latest = 'ok' | 'fail' | 'error' | 'unsupported'
/** Somewhere a check runs from. `id` null is the TOD server. `kinds` null: the agent has not said what it can run. */
export type Place = { id: string | null; name: string; kinds: Kind[] | null }
export type PlaceVerdict = {
  id: string | null
  name: string
  // Silent covers no result, an old result and a place that could not run the check.
  state: 'failing' | 'passing' | 'silent'
  latest: Latest | null
  at: string | null
  latency_ms: number | null
  failures: number
}
export type Verdict = {
  state: 'failing' | 'partial' | 'passing' | 'unknown'
  since: string | null
  places: PlaceVerdict[]
}
export type CheckBody = {
  name: string
  kind: Kind
  target: string
  port: number | null
  options: Record<string, string | number>
  interval_s: number
  timeout_s: number
  from_server: boolean
  agents: string[]
  failing_after: number
  min_vantages: number
  device_id: string | null
  enabled: boolean
}
/** The server decides the verdict. A disabled check has none. */
export type Check = CheckBody & { id: string; verdict: Verdict | null }
export type Result = {
  at: string
  vantage_id: string | null
  state: Latest
  latency_ms: number | null
  loss_pct: number | null
  detail: Record<string, unknown> | null
}

const base = (tenant: string) => '/api/tenants/' + tenant + '/checks'

export const checksApi = {
  list: async (tenant: string) => (await api.get<{ items: Check[] }>(base(tenant))).data.items,
  places: async (tenant: string) => (await api.get<{ items: Place[] }>(base(tenant) + '/places')).data.items,
  results: async (tenant: string, id: string) =>
    (await api.get<{ items: Result[] }>(base(tenant) + '/' + id + '/results', { params: { limit: 100 } })).data.items,
  save: (tenant: string, body: CheckBody, id?: string) =>
    id ? api.put(base(tenant) + '/' + id, body) : api.post(base(tenant), body),
  remove: (tenant: string, id: string) => api.delete(base(tenant) + '/' + id),
}
