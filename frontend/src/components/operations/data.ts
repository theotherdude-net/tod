import type { InventoryDevice, HealthMetricPoint, InterfaceMetricPoint } from '@/lib/api'
import { counted, formatDateTime } from '@/lib/utils'

export function tenantDevices(rows: InventoryDevice[], tenant: string) {
  return rows.filter((d) => d.tenant_id === tenant)
}

export function percent(n: number | null) {
  return n == null ? '—' : n.toLocaleString(undefined, { maximumFractionDigits: 1 }) + '%'
}

export { formatDateTime as contact } from '@/lib/utils'

/** The start of "overnight": 18:00 local time on the day before `now`. */
export function overnight(now: Date) {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1, 18)
}

/** Backup states in the order shown: those that need action first. */
export const backupStates = [
  'Never backed up', 'Overdue', 'Failed', 'Verification failed', 'Disabled', 'Current',
]

/** The check opens two stored files and applies nothing, so the screen does not call it verification. */
export const backupWord = (state: string) =>
  state === 'Verification failed' ? 'File check failed' : state

export function fileCheck(d: {
  backup: string; backup_at: string | null; verified_at: string | null; encryption_tier: number | null
}) {
  if (d.encryption_tier !== 2) return d.backup_at ? 'Cannot be checked' : 'No backup'
  if (d.backup === 'Verification failed') return 'File check failed'
  return d.verified_at ? 'Checked ' + formatDateTime(d.verified_at) : 'Not checked'
}

/** A device absent from a successful count had none; before or without one, nothing is known. */
export function activity(
  counts: { changes: number; backups: number } | undefined, status: 'pending' | 'error' | 'success',
) {
  if (status !== 'success') return status === 'error' ? 'Not counted' : 'Counting…'
  const { changes = 0, backups = 0 } = counts ?? {}
  return (changes ? counted(changes, 'change', 'changes') : 'No changes') + ' · ' +
    (backups ? counted(backups, 'backup', 'backups') : 'No backups')
}

// Mirror the range-dependent time_bucket intervals in backend/app/routers/metrics.py.
// Materialize missing buckets so the chart never draws through a telemetry gap.
export function samples(hours: 1 | 6 | 24, end: number, health: HealthMetricPoint[], traffic: InterfaceMetricPoint[]) {
  const interval = (hours === 1 ? 1 : hours === 6 ? 5 : 15) * 60_000
  const first = Math.floor((end - hours * 3_600_000) / interval) * interval
  const cpu = new Map(health.map((p) => [Date.parse(p.bucket), p]))
  const links = new Map(traffic.map((p) => [Date.parse(p.bucket), p]))
  const rows = []
  for (let t = first; t <= end; t += interval) {
    const h = cpu.get(t)
    const link = links.get(t)
    rows.push({
      time: t, CPU: h?.avg_cpu ?? null, Memory: h?.avg_mem_pct ?? null,
      RX: link?.avg_rx_bps == null ? null : link.avg_rx_bps / 1e6,
      TX: link?.avg_tx_bps == null ? null : link.avg_tx_bps / 1e6,
    })
  }
  return rows
}
