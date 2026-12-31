// Each state has a shape of its own, so none is told by color alone.
const ring = <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
const states = {
  online: [<circle cx="6" cy="6" r="5" />, 'Online', 'text-success'],
  degraded: [<>{ring}<path d="M6 1.5a4.5 4.5 0 0 0 0 9Z" /></>, 'Degraded', 'text-warning'],
  offline: [<path d="M6 .6a5.4 5.4 0 1 0 0 10.8A5.4 5.4 0 0 0 6 .6Zm2.6 7.1-.9.9L6 6.9 4.3 8.6l-.9-.9L5.1 6 3.4 4.3l.9-.9L6 5.1l1.7-1.7.9.9L6.9 6Z" />, 'Offline', 'text-error'],
  stale: [<circle cx="6" cy="6" r="4.4" fill="none" stroke="currentColor" strokeWidth="1.9" strokeDasharray="2.6 2" />, 'Stale', 'text-warning'],
  unknown: [ring, 'Unknown', 'text-text-muted'],
} as const

export function DeviceStatus({ status, stale, maintenance }: { status: string; stale?: boolean; maintenance?: boolean }) {
  const key = stale && status !== 'offline' ? 'stale' : status
  const [shape, label, color] = Object.hasOwn(states, key)
    ? states[key as keyof typeof states]
    : states.unknown
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2 text-xs">
      {maintenance && <span className="font-medium text-accent">Maintenance</span>}
      <span className={color + ' inline-flex items-center gap-1.5 whitespace-nowrap'}>
        <svg aria-hidden viewBox="0 0 12 12" className="size-2.5 shrink-0 fill-current">{shape}</svg>
        {label}
      </span>
    </span>
  )
}
