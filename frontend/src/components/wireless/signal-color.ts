/**
 * Returns a Tailwind text color class based on wireless signal strength.
 *
 * Thresholds:
 *   >= -65 dBm  -> green (good)
 *   >= -75 dBm  -> yellow (marginal)
 *   <  -75 dBm  -> red (poor)
 */
export const goodSignal = -65
export const fairSignal = -75

export function signalColor(dbm: number | null): string {
  if (dbm == null) return 'text-text-muted'
  if (dbm >= goodSignal) return 'text-success'
  if (dbm >= fairSignal) return 'text-warning'
  return 'text-error'
}
