import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Bell, HardDrive } from 'lucide-react'
import { cn, relativeTime, formatDateTime } from '@/lib/utils'
import { eventsApi, type DashboardEvent, type EventsParams } from '@/lib/eventsApi'
import { DeviceLink } from '@/components/ui/device-link'

export interface EventsTimelineProps {
  tenantId: string
  isSuperAdmin: boolean
}

type EventFilter = EventsParams['event_type'] | undefined

const FILTERS: { label: string; value: EventFilter }[] = [
  { label: 'All', value: undefined },
  { label: 'Alerts', value: 'alert' },
  { label: 'Backups', value: 'config_backup' },
]

/** Maps event severity to a text color class. */
function severityColor(severity: DashboardEvent['severity']): string {
  switch (severity) {
    case 'critical':
      return 'text-error'
    case 'warning':
      return 'text-warning'
    case 'info':
      return 'text-accent'
    default:
      return 'text-text-muted'
  }
}

/** Returns the appropriate icon for an event type. */
function EventIcon({ event }: { event: DashboardEvent }) {
  switch (event.event_type) {
    case 'alert':
      return <Bell className={cn('h-4 w-4', severityColor(event.severity))} />
    case 'config_backup':
      return <HardDrive className="h-4 w-4 text-accent" />
    default:
      return <Bell className="h-4 w-4 text-text-muted" />
  }
}


export function EventsTimeline({ tenantId, isSuperAdmin }: EventsTimelineProps) {
  const [filterType, setFilterType] = useState<EventFilter>(undefined)

  const { data: events, isLoading, isError, refetch } = useQuery({
    queryKey: ['dashboard-events', tenantId, filterType],
    queryFn: () =>
      eventsApi.getEvents(tenantId, {
        limit: 50,
        event_type: filterType || undefined,
      }),
    staleTime: 30_000,
    enabled: !!tenantId,
  })

  return (
    <div className="bg-panel border border-border rounded-lg">
      <div className="px-3 py-2 border-b border-border-subtle bg-elevated rounded-t-[calc(var(--radius)-1px)] flex items-center justify-between">
        <span className="text-[7px] font-medium text-text-muted uppercase tracking-[1.5px]">
          Recent events
        </span>
        <div className="flex gap-0.5">
          {FILTERS.map((f) => (
            <button
              key={f.label}
              onClick={() => setFilterType(f.value)}
              className={cn(
                'px-1.5 py-0.5 rounded-sm text-[10px] font-medium transition-[background-color,color] duration-[50ms]',
                filterType === f.value
                  ? 'bg-accent-soft text-accent'
                  : 'text-text-muted hover:text-text-secondary',
              )}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>
      <div>
        {isSuperAdmin && !tenantId ? (
          <div className="py-5 text-center text-[9px] text-text-muted">
            Select an organization to view events
          </div>
        ) : isLoading ? (
          <div className="py-5 text-center text-[9px] text-text-muted">
            Loading…
          </div>
        ) : isError && !events ? (
          <p role="alert" className="p-3 text-sm">
            Recent events unavailable. <button className="underline" onClick={() => refetch()}>Retry</button>
          </p>
        ) : !events || events.length === 0 ? (
          <div className="py-5 text-center text-[9px] text-text-muted">
            No recent events
          </div>
        ) : (
          <div className="max-h-[400px] overflow-y-auto divide-y divide-border-subtle">
            {events.map((event) => (
              <div
                key={event.id}
                className="flex items-center gap-2.5 px-3 py-1.5"
              >
                <div className="shrink-0">
                  <EventIcon event={event} />
                </div>
                <div className="flex-1 min-w-0">
                  <span className="text-xs text-text-primary truncate block">
                    {event.title.replace(/agent:[a-f0-9-]{36}:[^: ]+:[a-f0-9-]{36}/gi, 'Remote check')}
                  </span>
                  <span className="text-[10px] text-text-muted truncate block">
                    {event.description}
                    {event.device_hostname && (
                      <span className="ml-1 text-text-secondary">
                        &mdash;{' '}
                        {event.device_id ? (
                          <DeviceLink tenantId={tenantId} deviceId={event.device_id}>
                            {event.device_hostname}
                          </DeviceLink>
                        ) : (
                          event.device_hostname
                        )}
                      </span>
                    )}
                  </span>
                </div>
                <span title={formatDateTime(event.timestamp)} className="text-xs text-text-muted whitespace-nowrap shrink-0">
                  {relativeTime(event.timestamp)}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
