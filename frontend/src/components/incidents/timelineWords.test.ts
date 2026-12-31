import { describe, expect, it } from 'vitest'
import {
  clockWords, duration, kindWords, latestChanges, timeWords, truncationWords, type Entry,
} from './timelineWords'

const entry = (more: Partial<Entry>): Entry => ({
  at: '2026-03-01T10:00:00Z', at_source: 'received', kind: 'log', device_id: 'd1', hostname: 'gw-1',
  title: 'link down', severity: null, source_ref: null, ...more,
})

describe('kindWords', () => {
  it.each([
    ['alert', 'Alert'], ['recovery', 'Recovery'], ['recovered', 'Recovery'],
    ['config_change', 'Configuration change'], ['firmware', 'Firmware'], ['backup', 'Backup'],
    ['dependency_changed', 'Dependency changed'], ['note', 'Note'], ['team_note', 'Note'],
    ['team_resolution', 'Resolution note'], ['operator_action', 'Operator action'], ['log', 'Log'],
    ['trap', 'Trap'], ['link_finding', 'Link finding'], ['check', 'Check'],
    ['flow_summary', 'Traffic flows'], ['maintenance', 'Maintenance'], ['gap', 'No data'],
  ])('names %s as %s', (kind, words) => expect(kindWords(kind)).toBe(words))

  it('shows a kind it does not know in readable words and never drops it', () => {
    expect(kindWords('new_kind')).toBe('New kind')
    expect(kindWords('')).toBe('Unknown kind')
  })
})

describe('clockWords', () => {
  it('says whose clock the time came from', () => {
    expect(clockWords('device')).toBe('device clock')
    expect(clockWords('received')).toBe('when received')
    expect(clockWords('collected')).toBe('when collected')
  })
})

describe('timeWords', () => {
  it('gives the time in the zone asked for, with seconds, and in UTC', () => {
    expect(timeWords('2026-03-01T23:05:09Z', 'America/Chicago')).toEqual({
      time: '17:05:09', day: 'Mar 1, 2026', utc: '2026-03-01 23:05:09 UTC',
    })
  })

  it('puts a time after local midnight on the local day', () => {
    expect(timeWords('2026-03-01T23:05:09Z', 'Asia/Tokyo')).toMatchObject({ time: '08:05:09', day: 'Mar 2, 2026' })
  })

  it('does not invent a time from a value it cannot read', () => {
    expect(timeWords('not a time', 'UTC')).toEqual({ time: '—', day: '—', utc: '—' })
    expect(timeWords('', 'UTC')).toEqual({ time: '—', day: '—', utc: '—' })
  })
})

describe('duration', () => {
  it.each([
    ['2026-03-01T10:00:00Z', '2026-03-01T10:00:00Z', '0 s'],
    ['2026-03-01T10:00:00Z', '2026-03-01T10:00:45Z', '45 s'],
    ['2026-03-01T10:00:00Z', '2026-03-01T10:05:00Z', '5 min'],
    ['2026-03-01T10:00:00Z', '2026-03-01T10:05:30Z', '5 min 30 s'],
    ['2026-03-01T10:00:00Z', '2026-03-01T12:05:59Z', '2 h 5 min'],
    ['2026-03-01T10:00:00Z', '2026-03-03T13:00:00Z', '2 d 3 h'],
  ])('from %s to %s is %s', (from, to, words) => expect(duration(from, to)).toBe(words))

  it('is unknown when either end is missing, unreadable or the end comes first', () => {
    expect(duration('2026-03-01T10:00:00Z', null)).toBe('—')
    expect(duration('x', '2026-03-01T10:00:00Z')).toBe('—')
    expect(duration('2026-03-01T10:00:00Z', '2026-03-01T09:00:00Z')).toBe('—')
  })
})

describe('latestChanges', () => {
  it('keeps configuration, firmware and dependency changes, last first', () => {
    const entries = [
      entry({ kind: 'config_change', at: '2026-03-01T09:00:00Z', title: 'first' }),
      entry({ kind: 'log', at: '2026-03-01T09:30:00Z' }),
      entry({ kind: 'firmware', at: '2026-03-01T09:50:00Z', title: 'third' }),
      entry({ kind: 'dependency_changed', at: '2026-03-01T09:40:00Z', title: 'second' }),
      entry({ kind: 'alert', at: '2026-03-01T10:00:00Z' }),
    ]
    expect(latestChanges(entries).map(e => e.title)).toEqual(['third', 'second', 'first'])
  })

  it('keeps the given order for changes at the same instant and returns none when there are none', () => {
    const same = [entry({ kind: 'firmware', title: 'a' }), entry({ kind: 'config_change', title: 'b' })]
    expect(latestChanges(same).map(e => e.title)).toEqual(['a', 'b'])
    expect(latestChanges([entry({ kind: 'log' })])).toEqual([])
  })
})

describe('truncationWords', () => {
  it('says how many of a kind are shown out of how many', () => {
    expect(truncationWords({ kind: 'log', shown: 200, total: 100000 })).toBe('Log: 200 of 100,000 shown')
  })
})
