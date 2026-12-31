export const CATEGORIES: Record<string, string> = {
  generic: 'Any device', switch: 'Switch', router: 'Router', access_point: 'Access point', ups: 'UPS', printer: 'Printer', server: 'Server',
}
export const TYPES: Record<string, string> = {
  gauge32: 'Gauge', counter32: 'Counter32', counter64: 'Counter64', integer: 'Integer', string: 'String', timeticks: 'TimeTicks',
}

export interface Reading { oid: string; name: string; type: string }
export interface PollGroup { interval_multiplier: number; label?: string; scalars: Reading[]; tables: unknown[] }
export const SPEEDS = ['fast', 'standard', 'slow'] as const
export type Speed = (typeof SPEEDS)[number]
export type Groups = Record<Speed, PollGroup>

const EVERY: Record<Speed, number> = { fast: 1, standard: 5, slow: 30 }

/** The three groups of a template. What one lacks starts empty at its usual interval. */
export function groupsFrom(contents?: Record<string, unknown>): Groups {
  const saved = (contents?.poll_groups ?? {}) as Partial<Groups>
  const group = (speed: Speed): PollGroup => ({
    ...saved[speed],
    interval_multiplier: saved[speed]?.interval_multiplier ?? EVERY[speed],
    scalars: saved[speed]?.scalars ?? [],
    tables: saved[speed]?.tables ?? [],
  })
  return { fast: group('fast'), standard: group('standard'), slow: group('slow') }
}

export const often = (group: PollGroup) =>
  group.interval_multiplier === 1 ? 'Every poll' : `Every ${group.interval_multiplier} polls`
