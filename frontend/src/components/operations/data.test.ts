import { describe, expect, it } from 'vitest'
import type { FleetDevice, HealthMetricPoint, InterfaceMetricPoint } from '@/lib/api'
import { activity, backupWord, fileCheck, overnight, samples, tenantDevices, percent } from './data'

describe('Operations', () => {
  it('only selects devices from the active organization', () => {
    const rows = [{ id: 'a', tenant_id: 'west' }, { id: 'b', tenant_id: 'east' }] as FleetDevice[]
    expect(tenantDevices(rows, 'east')).toEqual([rows[1]])
    expect(tenantDevices(rows, 'other')).toEqual([])
  })

  it('distinguishes a measured zero from missing data', () => {
    expect(percent(0)).toBe('0%')
    expect(percent(null)).toBe('—')
    const end = Date.parse('2026-12-15T19:00:15Z')
    const bucket = '2026-12-15T18:58:00Z'
    const health = [{ bucket, avg_cpu: 0, avg_mem_pct: 25 }] as HealthMetricPoint[]
    const traffic = [{ bucket, avg_rx_bps: 1_500_000, avg_tx_bps: 0 }] as InterfaceMetricPoint[]
    const points = samples(1, end, health, traffic)
    expect(points.at(-3)).toMatchObject({ CPU: 0, Memory: 25, RX: 1.5, TX: 0 })
    expect(points.at(-2)).toMatchObject({ CPU: null, Memory: null, RX: null, TX: null })
    expect(points.at(-1)?.time).toBe(end - 15_000)
  })

  it.each([[1, 1], [6, 5], [24, 15]] as const)('aligns %i hours to the API buckets', (hours, minutes) => {
    const rows = samples(hours, Date.parse('2026-12-15T13:16:15Z'), [], [])
    expect(rows[1].time - rows[0].time).toBe(minutes * 60_000)
    expect(rows[0].time % (minutes * 60_000)).toBe(0)
  })

  it('starts overnight at 18:00 local time on the previous day, across a month and a year', () => {
    expect(overnight(new Date(2026, 2, 10, 9, 30))).toEqual(new Date(2026, 2, 9, 18))
    expect(overnight(new Date(2026, 2, 10, 23, 59))).toEqual(new Date(2026, 2, 9, 18))
    expect(overnight(new Date(2026, 2, 1, 0, 0))).toEqual(new Date(2026, 1, 28, 18))
    expect(overnight(new Date(2027, 0, 1, 7))).toEqual(new Date(2026, 11, 31, 18))
  })

  it('tells unknown, loading and zero counts apart in words', () => {
    expect(activity(undefined, 'pending')).toBe('Counting…')
    expect(activity(undefined, 'error')).toBe('Not counted')
    expect(activity(undefined, 'success')).toBe('No changes · No backups')
    expect(activity({ changes: 1, backups: 1 }, 'success')).toBe('1 change · 1 backup')
    expect(activity({ changes: 1200, backups: 0 }, 'success')).toBe('1,200 changes · No backups')
  })

  it('words the file check without claiming more than files were opened', () => {
    const backup = { backup: 'Current', backup_at: '2026-03-09T02:00:00Z', verified_at: null, encryption_tier: 2 }
    expect(fileCheck(backup)).toBe('Not checked')
    expect(fileCheck({ ...backup, verified_at: '2026-03-09T03:00:00Z' })).toMatch(/^Checked /)
    expect(fileCheck({ ...backup, backup: 'Verification failed' })).toBe('File check failed')
    expect(fileCheck({ ...backup, encryption_tier: 1 })).toBe('Cannot be checked')
    expect(fileCheck({ ...backup, encryption_tier: null })).toBe('Cannot be checked')
    expect(fileCheck({ ...backup, encryption_tier: null, backup_at: null })).toBe('No backup')
    expect(backupWord('Verification failed')).toBe('File check failed')
    expect(backupWord('Overdue')).toBe('Overdue')
  })
})
