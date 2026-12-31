import type { Incident, IncidentDetail } from '@/lib/incidentsApi'
import { duration, timeWords, type Entry } from './timelineWords'

export const STATES = { open: 'Open', recovered: 'Recovered', closed: 'Closed' }
export const stateColor = ({ state, severity }: Pick<Incident, 'state' | 'severity'>) =>
  state !== 'open' ? 'text-text-muted' : severity === 'critical' ? 'text-error' : severity === 'warning' ? 'text-warning' : 'text-info'

/** How long it has lasted or did last, in words. */
export function lasting({ state, opened_at, ended_at }: Pick<Incident, 'state' | 'opened_at' | 'ended_at'>, now: string): string {
  const length = duration(opened_at, state === 'open' ? now : ended_at)
  if (length === '—') return 'Duration not known'
  return state === 'open' ? `${length} so far` : `Lasted ${length}`
}

/** Where, in a few words. */
export function places(devices: number, sites: string[]): string {
  const words = devices === 1 ? '1 device' : `${devices.toLocaleString('en-US')} devices`
  if (!sites.length) return words
  const shown = sites.slice(0, 3)
  if (sites.length > 3) shown.push(`${sites.length - 3} more ${sites.length === 4 ? 'site' : 'sites'}`)
  const last = shown.pop()!
  return `${words} at ${shown.length ? `${shown.join(', ')} and ${last}` : last}`
}

/** "Stopped responding: 10 devices, from 02:06:10 to 02:06:24". */
export function saidWords(line: IncidentDetail['said'][number], zone: string): string {
  const who = line.devices === 1 ? line.hostname ?? 'a removed device' : `${line.devices.toLocaleString('en-US')} devices`
  const [first, last] = [line.first, line.last].map((at) => timeWords(at, zone).time)
  const again = line.alerts > line.devices ? `, ${line.alerts.toLocaleString('en-US')} times` : ''
  return `${line.what}: ${who}${again}, ${first === last ? 'at ' + first : `from ${first} to ${last}`}`
}

export interface Change { entry: Entry; hostnames: string[] }
const SAME = 10 * 60_000
/** The same change on several devices within ten minutes, as one. The order given is kept. */
export function grouped(changes: Entry[]): Change[] {
  const out: Change[] = []
  for (const entry of changes) {
    const same = out.find((c) => c.entry.title === entry.title && Math.abs(Date.parse(c.entry.at) - Date.parse(entry.at)) <= SAME)
    const group = same ?? { entry, hostnames: [] }
    if (!same) out.push(group)
    if (entry.hostname && !group.hostnames.includes(entry.hostname)) group.hostnames.push(entry.hostname)
  }
  return out
}
