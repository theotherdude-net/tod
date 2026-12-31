import { api } from './api'

export const FINDINGS = ['flapping', 'errors_rising', 'speed_drop'] as const
export type Finding = (typeof FINDINGS)[number]
/** One interface over the window. Null is "cannot be known" and is never zero. The server decides the findings. */
export type LinkRow = {
  interface: string
  at: string | null
  oper_up: boolean | null
  speed_mbps: number | null
  median_speed_mbps: number | null
  errors: number | null
  fcs_errors: number | null
  drops: number | null
  link_downs: number | null
  // A measure the server could not work out is absent.
  measures: Partial<Record<Finding, number>>
  findings: Finding[]
}
export type LinkHealth = {
  as_of: string
  // What the server left unexamined because there was too much of it. Empty when nothing was.
  cut?: ('samples' | 'events')[]
  // Where the examined span starts. Later than the window's start when something was cut.
  examined_from?: string
  window_minutes: number
  limits: Record<Finding, number>
  items: LinkRow[]
  unnamed_link_downs: number
}

export const linkHealthApi = {
  get: async (tenant: string, device: string) =>
    (await api.get<LinkHealth>('/api/tenants/' + tenant + '/devices/' + device + '/link-health')).data,
}
