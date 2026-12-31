import { api } from './api'
import type { Entry, Truncated } from '@/components/incidents/timelineWords'

export interface Incident {
  id: string
  state: 'open' | 'recovered' | 'closed'
  /** One sentence made from what was recorded. */
  title: string
  opened_at: string
  ended_at: string | null
  severity: 'critical' | 'warning' | 'info'
  sites: string[]
  devices: number
  alerts: number
  firing: number
  /** Firing alerts nobody has acknowledged. */
  waiting: number
}

export interface IncidentDetail extends Incident {
  /** The alerts by what they say, in the order each was first said. */
  said: { what: string; devices: number; hostname: string | null; alerts: number; first: string; last: string }[]
  /** At most 50. `devices` counts them all. */
  members: { id: string; hostname: string | null; site: string | null; status: string | null; firing: boolean }[]
  /** Last first, from a day before the start. */
  changes: Entry[]
  helped: { id: string; text: string; at: string; role: string | null; hostname: string | null; same_device: boolean; incident_id: string }[]
  /** The alert a new note belongs to, and the recovered one a verified fix needs. */
  note_alert: string | null
  fix_alert: string | null
}

export interface IncidentTimeline {
  entries: Entry[]
  truncated: Truncated[]
  devices: { id: string; hostname: string }[]
  devices_left_out: number
}

const base = (tenant: string) => `/api/tenants/${tenant}/incidents`
export const incidentsApi = {
  list: async (tenant: string, state: 'open' | 'past', limit: number) =>
    (await api.get<{ items: Incident[]; more: boolean }>(base(tenant), { params: { state, limit } })).data,
  get: async (tenant: string, id: string) => (await api.get<IncidentDetail>(`${base(tenant)}/${id}`)).data,
  timeline: async (tenant: string, id: string) => (await api.get<IncidentTimeline>(`${base(tenant)}/${id}/timeline`)).data,
  act: async (tenant: string, id: string, action: 'acknowledge' | 'close') =>
    (await api.post<{ changed: boolean; count: number }>(`${base(tenant)}/${id}/actions`, { action })).data,
}
