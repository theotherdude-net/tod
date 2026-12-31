import { counted } from '@/lib/utils'
import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useRouterState } from '@tanstack/react-router'
import { tiers } from '@/lib/licenseTiers'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { getLicenseStatus } from '@/lib/settingsApi'

const hours = 24
const delay = hours * 3_600_000

export function LicenseBanner() {
  const { user } = useAuth()
  const about = useRouterState({
    select: (s) => s.location.pathname === '/about',
  })
  const { data } = useQuery({
    queryKey: ['license-status'],
    enabled: isSuperAdmin(user),
    queryFn: getLicenseStatus,
    staleTime: 300_000,
    refetchInterval: 300_000,
    retry: false,
  })
  if (about || !user || !isSuperAdmin(user) || !data) return null
  const issues = (
    [
      'key_invalid',
      'over_limit',
      'over_org_limit',
      'updates_expired',
      'term_expired',
    ] as const
  )
    .filter((flag) => data[flag])
    .join(',')
  if (!issues) return null
  const message = data.key_invalid
    ? 'The license key is invalid.'
    : data.over_limit
      ? `${data.actual_devices.toLocaleString('en-US')} devices on a ${data.licensed_devices}-device ${tiers[data.tier]} license.`
      : data.over_org_limit
        ? 'TOD counts ' + counted(data.customer_orgs, 'customer', 'customers') + ' for MSP licensing.'
        : data.term_expired
          ? 'Your MSP term has ended.'
          : 'This release is outside your update period.'
  return (
    <LicenseNotice
      message={message}
      key={user.id + issues}
      userId={user.id}
      issues={issues}
    />
  )
}

export function LicenseNotice({
  userId,
  issues,
  message,
}: {
  message: string
  userId: string
  issues: string
}) {
  const storageKey = 'tod.licenseReminder.' + userId
  const [until, setUntil] = useState(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) ?? 'null')
      const remaining = saved?.until - Date.now()
      if (saved?.issues === issues && remaining > 0 && remaining <= delay)
        return Number(saved.until)
    } catch {
      /* Storage may be unavailable in private browsing. */
    }
    return 0
  })

  useEffect(() => {
    if (!until) return
    const timer = window.setTimeout(
      () => setUntil(0),
      Math.max(0, until - Date.now()),
    )
    return () => window.clearTimeout(timer)
  }, [until])

  if (until) return null
  function dismiss() {
    const next = Date.now() + delay
    setUntil(next)
    try {
      localStorage.setItem(storageKey, JSON.stringify({ issues, until: next }))
    } catch {
      /* The in-memory timer still works. */
    }
  }

  return (
    <div
      role="status"
      className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-gray-500/10 px-4 py-2 text-sm text-text-secondary"
    >
      <span>{message} Monitoring continues.</span>
      <Link to="/about" className="text-text-primary underline">
        {issues.includes('over_org_limit')
          ? 'Review ownership'
          : issues.includes('over_limit')
            ? 'Add a license'
            : 'Review license'}
      </Link>
      <button
        type="button"
        className="ml-auto hover:underline"
        onClick={dismiss}
      >
        Dismiss for {hours} hours
      </button>
    </div>
  )
}
