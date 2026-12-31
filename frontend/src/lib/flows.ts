import { api } from './api'

export type By = 'source' | 'destination' | 'conversation' | 'application'
export type FlowGroup = {
  device_id?: string
  src?: string
  dst?: string
  proto?: number
  service_port?: number
  app?: string
  app_source?: string
  bytes: number
  packets: number
  bytes_estimated: number | null
  time_estimated: boolean
}
export type Coverage = {
  exporter: string
  version: string | null
  rate: number | null
  rate_source: string | null
  last_seen: string | null
  first: string | null
  last: string | null
  total_bytes: number
  other_bytes: number
  // Null when any row they add up has no estimate. Absent from an older server.
  total_bytes_estimated?: number | null
  other_bytes_estimated?: number | null
  missing_packets: number
  missing_flows: number
  awaiting_template: number
  unusable: number
  datagrams: number
  interface: { index: number; name: string | null } | null
  compared_with_interface_counter: { ratio: number | null; reason: string | null }
}
export type Top = { items: FlowGroup[]; coverage: Coverage | null }
export type TopQuery = {
  from: string
  to?: string
  device_id?: string
  by?: By
  interface?: number
  interface_name?: string
  limit?: number
}

export const flowsApi = {
  top: async (tenant: string, params: TopQuery, signal?: AbortSignal) =>
    (await api.get<Top>('/api/tenants/' + tenant + '/flows/top', { params, signal })).data,
}

const count = (n: number) => n.toLocaleString('en-US')

/** Both ends from one reading of the clock. Left to fill the end itself, the server makes the window too long. */
export function flowWindow(hours: number, now = Date.now()) {
  return { from: new Date(now - hours * 3600000).toISOString(), to: new Date(now).toISOString() }
}

// Powers of 1,024 with the units RouterOS and the terminal use.
export function formatBytes(n: number) {
  if (n < 1024) return count(n) + ' B'
  const units = ['KiB', 'MiB', 'GiB', 'TiB']
  let i = -1
  do {
    n /= 1024
    i++
  } while (n >= 1024 && i < units.length - 1)
  return n.toFixed(1) + ' ' + units[i]
}

// Why TOD discarded something, as the collector and the API name it.
const REASONS: Record<string, string> = {
  // Packets a second for logs and traps, flow records a second for an exporter.
  rate_limit: 'This sender went over its rate limit',
  byte_limit: 'Too much data a second from this organization',
  overload: 'The collector was busy',
  invalid: 'Could not be read',
  unsupported_inform: 'SNMP informs are not supported',
  key_share: 'Detail dropped: this exporter reached its share of conversations',
  key_table: "Detail dropped: the collector's conversation table was full",
  stale: 'Arrived after the assignment changed',
  publish_failed: 'Could not be passed on for storage',
  storage_limit: 'Removed at the storage limit',
}

/** Words for a loss reason on the log and flow screens. A code without words is shown as it is. */
export const lossReason = (code: string) => (Object.hasOwn(REASONS, code) ? REASONS[code] : code)

const PROTOCOLS: Record<number, string> = { 1: 'ICMP', 6: 'TCP', 17: 'UDP', 58: 'ICMPv6', 132: 'SCTP' }

function service(g: FlowGroup) {
  const name = PROTOCOLS[g.proto ?? -1]
  if (!name) return 'Protocol ' + g.proto
  return g.service_port ? name + ' ' + g.service_port : name
}

/** The words for one row. A name taken from the port number is a guess and says so. */
export function groupLabel(by: By, g: Partial<FlowGroup>) {
  const row = g as FlowGroup
  if (by === 'source') return row.src ?? ''
  if (by === 'destination') return row.dst ?? ''
  if (by === 'conversation') return row.src + ' → ' + row.dst + ' · ' + service(row)
  if (!row.app) return service(row)
  return row.app + (row.app_source === 'port' ? ' (by port)' : '') + ' · ' + service(row)
}

const plural = (n: number, one: string, many: string) => count(n) + ' ' + (n === 1 ? one : many)

/** What to say beside every flow total. Built only from what the server stated. */
export function coverageLines(c: Coverage | null): { text: string; warn?: boolean }[] {
  if (!c) return [{ text: 'This device sent no flows in this window. That is different from zero traffic.' }]
  const lines: { text: string; warn?: boolean }[] = [
    {
      text:
        c.rate_source === 'unsampled'
          ? 'The exporter reports no sampling.'
          : c.rate
            ? 'The Estimated column is scaled up from 1 in ' + count(c.rate) + ' sampling.'
            : 'Sampling rate unknown. Bytes are as sent.',
    },
  ]
  const lost = [
    c.missing_flows && plural(c.missing_flows, 'flow record', 'flow records'),
    c.missing_packets && plural(c.missing_packets, 'export packet', 'export packets'),
  ].filter(Boolean)
  const waited =
    c.awaiting_template === 1
      ? '1 data set arrived before its template.'
      : c.awaiting_template > 1
        ? count(c.awaiting_template) + ' data sets arrived before their template.'
        : ''
  if (lost.length || waited)
    lines.push({
      text: [lost.length ? 'Lost in this window: ' + lost.join(', ') + '.' : '', waited].filter(Boolean).join(' '),
      warn: true,
    })
  if (c.other_bytes > 0)
    lines.push({
      text:
        formatBytes(c.other_bytes) +
        (c.other_bytes_estimated ? ' as sent (' + formatBytes(c.other_bytes_estimated) + ' estimated)' : '') +
        ' in smaller conversations is not listed.',
    })
  const ratio = c.compared_with_interface_counter.ratio
  if (ratio != null) {
    // More than 5% away from the counter is marked, in words. No cause is given.
    const side = ratio < 0.95 ? 'lower' : ratio > 1.05 ? 'higher' : ''
    lines.push({
      text:
        'Flows account for ' + Math.round(ratio * 100) + '% of the interface counter in this window.' +
        (side && ' That is ' + side + ' than the interface counter.'),
      warn: !!side,
    })
  }
  // An interface was applied and the server could not compare it. Without one, the reason is not about this answer.
  else if (c.interface && c.compared_with_interface_counter.reason)
    lines.push({ text: 'Not compared with the interface counter: ' + c.compared_with_interface_counter.reason })
  lines.push({ text: 'Traffic forwarded in hardware may be missing.' })
  return lines
}
