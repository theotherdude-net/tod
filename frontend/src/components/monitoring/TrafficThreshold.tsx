import { NativeSelect } from '@/components/ui/native-select'
import { useState } from 'react'
import type { InterfaceMetricPoint } from '@/lib/api'

const choices = [0, 1000, 10000, 100000, 1000000]
const key = 'tod.traffic.minimumPeakBps'

export function useTrafficThreshold() {
  const [minimum, setMinimum] = useState(() => {
    try {
      const saved = Number(localStorage.getItem(key) ?? 1000)
      if (choices.includes(saved)) return saved
    } catch {
      /* Storage may be disabled. */
    }
    return 1000
  })
  const control = (
    <label className="flex items-center gap-2 text-sm text-text-secondary">
      Minimum peak
      <NativeSelect
        value={minimum}
        onChange={(e) => {
          setMinimum(Number(e.target.value))
          try {
            localStorage.setItem(key, e.target.value)
          } catch {
            /* Keep the in-memory preference. */
          }
        }}
      >
        {choices.map((c) => (
          <option key={c} value={c}>
            {c === 0 ? 'Show all' : c === 1000000 ? '1 Mbps' : c / 1000 + ' kbps'}
          </option>
        ))}
      </NativeSelect>
    </label>
  )
  return { minimum, control }
}

export function activeNames(rows: InterfaceMetricPoint[], minimum: number) {
  return new Set(
    rows
      .filter(
        (r) =>
          Math.max(r.max_rx_bps ?? r.avg_rx_bps ?? 0, r.max_tx_bps ?? r.avg_tx_bps ?? 0) >= minimum,
      )
      .map((r) => r.interface),
  )
}

// Keep menu order stable. Only the automatic choice should skip blank charts.
export function chartInterface(rows: InterfaceMetricPoint[], names: string[], selected: string) {
  if (names.includes(selected)) return selected
  const measured = new Set<string>()
  const active = new Set<string>()
  for (const { interface: name, avg_rx_bps: rx, avg_tx_bps: tx } of rows) {
    if (rx != null || tx != null) measured.add(name)
    if ((rx ?? 0) > 0 || (tx ?? 0) > 0) active.add(name)
  }
  return names.find((n) => active.has(n)) ?? names.find((n) => measured.has(n)) ?? names[0]
}
