import type { AlertRule } from '@/lib/alertsApi'

export const METRICS = [
  { value: 'cpu_load', label: 'CPU Load (%)' },
  { value: 'memory_used_pct', label: 'Memory Used (%)' },
  { value: 'disk_used_pct', label: 'Disk Used (%)' },
  { value: 'temperature', label: 'Temperature' },
  { value: 'signal_strength', label: 'Signal Strength (dBm)' },
  { value: 'ccq', label: 'CCQ (%)' },
  { value: 'client_count', label: 'Client Count' },
  { value: 'link_flapping', label: 'Link-downs in 15 minutes' },
  { value: 'link_errors_rising', label: 'Intervals in a row with link errors rising' },
  { value: 'link_speed_drop', label: 'Link speed below its 24-hour median (%)' },
]

// Link metrics, each with the comparison and threshold of the organization's default rule.
// A healthy link measures zero, and the server refuses a link rule that is true at zero.
export const LINK_START: Record<string, [string, number]> = {
  link_flapping: ['gte', 3],
  link_errors_rising: ['gte', 3],
  link_speed_drop: ['gte', 10],
}

export const OPERATORS = [
  { value: 'gt', label: '>' },
  { value: 'lt', label: '<' },
  { value: 'gte', label: '>=' },
  { value: 'lte', label: '<=' },
]

export function operatorLabel(op: string): string {
  return OPERATORS.find((o) => o.value === op)?.label ?? op
}

export function metricLabel(metric: string): string {
  return METRICS.find((m) => m.value === metric)?.label ?? metric
}

/** The default rule that watches for devices going offline. It has nothing to set but whom it tells. */
export const isOfflineRule = (rule?: Pick<AlertRule, 'metric'> | null) => rule?.metric === 'device_offline'

export const conditionOf = (rule: AlertRule) =>
  isOfflineRule(rule)
    ? 'Device is offline'
    : `${metricLabel(rule.metric)} ${operatorLabel(rule.operator)} ${rule.threshold} for ${rule.duration_polls} ${rule.duration_polls === 1 ? 'check' : 'checks'}`
