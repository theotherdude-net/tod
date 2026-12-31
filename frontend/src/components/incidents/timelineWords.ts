// Words for an incident timeline. Pure: every time and zone is passed in.

/** One timeline row as the server sends it. */
export interface Entry {
  at: string
  at_source: 'device' | 'received' | 'collected'
  kind: string
  device_id: string | null
  hostname: string | null
  title: string
  severity: string | null
  source_ref: unknown
  vantage?: string
  scope_withheld?: unknown
  late?: boolean
}

const KINDS: Record<string, string> = {
  alert: 'Alert',
  recovery: 'Recovery',
  recovered: 'Recovery',
  config_change: 'Configuration change',
  firmware: 'Firmware',
  backup: 'Backup',
  dependency_changed: 'Dependency changed',
  note: 'Note',
  team_note: 'Note',
  team_resolution: 'Resolution note',
  operator_action: 'Operator action',
  log: 'Log',
  trap: 'Trap',
  link_finding: 'Link finding',
  check: 'Check',
  flow_summary: 'Traffic flows',
  maintenance: 'Maintenance',
  gap: 'No data',
}

/** A kind the page does not know is still shown, in readable words. */
export function kindWords(kind: string): string {
  if (KINDS[kind]) return KINDS[kind]
  const words = kind.replace(/_/g, ' ').trim()
  return words ? words[0].toUpperCase() + words.slice(1) : 'Unknown kind'
}

const CLOCKS: Record<Entry['at_source'], string> = {
  device: 'device clock',
  received: 'when received',
  collected: 'when collected',
}
export const clockWords = (source: Entry['at_source']): string => CLOCKS[source] ?? source

const two = (n: number) => String(n).padStart(2, '0')

/** Time of day and day in the given zone, and the same instant in UTC. */
export function timeWords(at: string, zone: string): { time: string; day: string; utc: string } {
  const date = new Date(at)
  if (!at || !Number.isFinite(date.getTime())) return { time: '—', day: '—', utc: '—' }
  const local = (options: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat('en-US', { timeZone: zone, ...options }).format(date)
  return {
    time: local({ hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }),
    day: local({ year: 'numeric', month: 'short', day: 'numeric' }),
    utc:
      `${date.getUTCFullYear()}-${two(date.getUTCMonth() + 1)}-${two(date.getUTCDate())} ` +
      `${two(date.getUTCHours())}:${two(date.getUTCMinutes())}:${two(date.getUTCSeconds())} UTC`,
  }
}

/** The two largest units of the time between two instants; unknown when it cannot be told. */
export function duration(from: string | null | undefined, to: string | null | undefined): string {
  const seconds = Math.floor((Date.parse(to ?? '') - Date.parse(from ?? '')) / 1000)
  if (!Number.isFinite(seconds) || seconds < 0) return '—'
  const units: [number, string][] = [
    [Math.floor(seconds / 86400), 'd'],
    [Math.floor((seconds % 86400) / 3600), 'h'],
    [Math.floor((seconds % 3600) / 60), 'min'],
    [seconds % 60, 's'],
  ]
  const first = units.findIndex(([n]) => n > 0)
  if (first < 0) return '0 s'
  return units.slice(first, first + 2).filter(([n]) => n > 0).map(([n, unit]) => `${n} ${unit}`).join(' ')
}

const CHANGES = new Set(['config_change', 'firmware', 'dependency_changed'])

/** Recorded changes, last first; entries at the same instant keep the order given. */
export function latestChanges(entries: Entry[]): Entry[] {
  return entries
    .filter(e => CHANGES.has(e.kind))
    .map((e, i) => ({ e, i }))
    .sort((a, b) => Date.parse(b.e.at) - Date.parse(a.e.at) || a.i - b.i)
    .map(({ e }) => e)
}

/** A kind the server cut short, with both counts. */
export interface Truncated { kind: string; shown: number; total: number | null }
export const truncationWords = ({ kind, shown, total }: Truncated): string =>
  `${kindWords(kind)}: ${total ? '' : 'the first '}${shown.toLocaleString('en-US')}${total ? ` of ${total.toLocaleString('en-US')}` : ''} shown`
