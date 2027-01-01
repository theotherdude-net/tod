import { useEffect, useState } from 'react'
import { formatDateTime } from '@/lib/utils'
import type { FleetWorkspace, WorkspaceOptions as Options } from '@/lib/api'

// Only the tenant segment belongs in a device link. The selected integration
// and its source ID belong to the API request.
export function integrationDeviceHref(base: string, deviceId?: string) {
  const tenant = /^\/api\/tenants\/([\w-]+)\/integrations\//.exec(base)?.[1]
  if (!tenant || !deviceId || !/^[\w-]+$/.test(deviceId)) return undefined
  return '/tenants/' + encodeURIComponent(tenant) + '/devices/' + encodeURIComponent(deviceId)
}

export type Scope = {
  index: FleetWorkspace
  tenant?: string | null
  change: (v: Partial<Options>) => void
  options: Options
}
export function useSearchTerm(term: string, change: (term: string) => void) {
  const [draft, setDraft] = useState(term)
  const [previous, setPrevious] = useState(term)
  if (previous !== term) {
    setPrevious(term)
    setDraft(term)
  }
  useEffect(() => {
    if (draft === term) return
    const timer = setTimeout(() => change(draft), 200)
    return () => clearTimeout(timer)
  }, [draft, term, change])
  return [draft, setDraft] as const
}
export const stamp = (t: string | null) => (t ? formatDateTime(t) : 'Never')
export function uptime(t: number | null) {
  if (t == null) return '—'
  const h = Math.floor(t / 3600)
  return h > 23
    ? Math.floor(h / 24) + 'd ' + (h % 24) + 'h'
    : h + 'h ' + (Math.floor(t / 60) % 60) + 'm'
}
export const pct = (v: number | null) => (v == null ? '—' : v + '%')
