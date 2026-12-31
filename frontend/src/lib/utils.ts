import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatUptime(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  const d = Math.floor(seconds / 86400)
  const h = Math.floor((seconds % 86400) / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  if (d > 0) return `${d}d ${h}h`
  if (h > 0) return `${h}h ${m}m`
  return `${m}m`
}

export function formatDate(dateStr: string | null | undefined): string {
  if (!dateStr) return '—'
  return new Date(dateStr).toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}

const timestamp = new Intl.DateTimeFormat('en-US', {
  year:'numeric', month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', hourCycle:'h23',
})
export const timeZone = timestamp.resolvedOptions().timeZone
export function formatDateTime(dateStr: string | number | null | undefined): string {
  if (dateStr == null || dateStr === '') return '—'
  const date = new Date(dateStr)
  return Number.isFinite(date.getTime()) ? timestamp.format(date) : '—'
}

export function relativeTime(iso?: string | null) {
  if (!iso) return '—'
  const seconds = Math.floor((Date.now() - Date.parse(iso)) / 1000)
  if (!Number.isFinite(seconds)) return '—'
  if (seconds < 0) return formatDateTime(iso)
  if (seconds < 60) return 'just now'
  if (seconds < 3600) return Math.floor(seconds / 60) + ' min ago'
  if (seconds < 86400) return Math.floor(seconds / 3600) + ' hr ago'
  const days = Math.floor(seconds / 86400)
  return days + (days === 1 ? ' day ago' : ' days ago')
}

export function shortModel(model?: string | null) {
  return model?.startsWith('CHR QEMU') ? 'CHR (virtual)' : model
}

/** A number with its noun: "1 device", "2 devices". */
export const counted = (n: number, one: string, many: string) =>
  n.toLocaleString('en-US') + ' ' + (n === 1 ? one : many)

/** A moment as a date-and-time field wants it, in this browser's zone. */
export function dateTimeField(at: string | number | Date, seconds = false) {
  const time = new Date(at)
  return new Date(time.getTime() - time.getTimezoneOffset() * 60000).toISOString().slice(0, seconds ? 19 : 16)
}

/** Items sharing a key, in first-seen order. (Map.groupBy needs newer browsers than TOD supports.) */
export function groupsOf<T>(items: T[], key: (item: T) => string): T[][] {
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const own = groups.get(key(item))
    if (own) own.push(item)
    else groups.set(key(item), [item])
  }
  return [...groups.values()]
}
