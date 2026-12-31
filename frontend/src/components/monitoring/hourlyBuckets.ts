import type { InterfaceMetricPoint } from '@/lib/api'

export function hourlyBuckets(data: InterfaceMetricPoint[], end: number) {
  const minute = (ms: number) => Math.floor(ms / 60000)
  const samples = new Map(data.map((r) => [minute(Date.parse(r.bucket)), r]))
  return Array.from({ length: 61 }, (_, i) => {
    const at = minute(end) - 60 + i
    return (
      samples.get(at) ?? {
        bucket: new Date(at * 60000).toISOString(),
        avg_rx_bps: null,
        avg_tx_bps: null,
      }
    )
  })
}

// Keep elapsed time on the x-axis. Only omit empty buckets between nearby
// observations. A reported null and a long silence both break the line.
export function hourlySeries(data: InterfaceMetricPoint[], end: number) {
  const rows = hourlyBuckets(data, end)
  const observations = rows.flatMap((r, i) => ('interface' in r ? [i] : []))
  const gaps = observations
    .slice(1)
    .map((i, n) => i - observations[n])
    .sort((a, b) => a - b)
  const cadence = Math.min(5, gaps[Math.floor((gaps.length - 1) / 2)] ?? 1)
  const skip = new Set<number>()
  for (let n = 1; n < observations.length; n++) {
    const left = observations[n - 1],
      right = observations[n]
    if (right - left <= 2 * cadence) {
      for (let i = left + 1; i < right; i++) skip.add(i)
    }
  }
  return rows.filter((_, i) => !skip.has(i))
}
