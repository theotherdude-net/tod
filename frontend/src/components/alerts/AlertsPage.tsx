import { PageHeader } from '@/components/ui/page-header'
/**
 * AlertsPage — Active alerts and alert history with filtering, acknowledge, and silence.
 */

import { useState } from 'react'
import { Link } from '@tanstack/react-router'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { IncidentNotes } from './IncidentNotes'
import { DeviceLink } from '@/components/ui/device-link'
import {
  Bell,
  BellOff,
  BellRing,
  CheckCircle,
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
} from 'lucide-react'
import { alertsApi, type AlertEvent, type AlertsFilterParams } from '@/lib/alertsApi'
import { Input } from '@/components/ui/input'
import { canWrite, useAuth, isSuperAdmin } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { Severity } from '@/components/ui/severity'
import { Button } from '@/components/ui/button'
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { toast } from '@/components/ui/toast'
import { cn, formatDateTime } from '@/lib/utils'
import { TableSkeleton } from '@/components/ui/page-skeleton'
import { EmptyState } from '@/components/ui/empty-state'

/** The server reads no further than this across organizations. */
const FLEET_ROWS = 1000

function StatusIcon({ status }: { status: string }) {
  if (status === 'firing') return <BellRing className="h-4 w-4 text-error" />
  if (status === 'resolved') return <CheckCircle className="h-4 w-4 text-success" />
  if (status === 'flapping') return <AlertTriangle className="h-4 w-4 text-warning" />
  return <Bell className="h-4 w-4 text-text-muted" />
}

function timeAgo(dateStr: string): string {
  const diff = Date.now() - new Date(dateStr).getTime()
  const mins = Math.floor(diff / 60000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hours = Math.floor(mins / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.floor(hours / 24)
  return `${days}d ago`
}

function AlertRow({
  alert,
  selection,
  onAcknowledge,
  onSilence,
}: {
  alert: AlertEvent
  selection?: React.ReactNode
  onAcknowledge: (alert: AlertEvent) => void
  onSilence: (alert: AlertEvent, minutes: number) => void
}) {
  const { user } = useAuth()
  const isSilenced = alert.silenced_until && new Date(alert.silenced_until) > new Date()

  return (
    <div className="flex flex-wrap items-center gap-3 px-4 py-3 border-b border-border-subtle last:border-0 hover:bg-elevated/50">
      {selection}
      {/* A row in this list is active unless it says otherwise. */}
      {alert.status !== 'firing' && <StatusIcon status={alert.status} />}
      <Severity value={alert.severity} />

      <div className="w-full min-w-0 md:flex-1 [overflow-wrap:anywhere]">
        <div className="flex items-center gap-2">
          <span className="text-sm text-text-primary ">
            {alert.message ?? `${alert.metric} ${alert.value ?? ''}`}
          </span>
          {alert.is_flapping && (
            <span className="text-xs text-warning/80 border border-warning/40 rounded px-1">
              flapping
            </span>
          )}
          {isSilenced && <BellOff className="h-3 w-3 text-text-muted" />}
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-text-muted mt-0.5">
          <DeviceLink tenantId={alert.tenant_id} deviceId={alert.device_id}>
            {alert.device_hostname ?? alert.device_id.slice(0, 8)}
          </DeviceLink>
          {alert.tenant_name && <span className="text-text-secondary">{alert.tenant_name}</span>}
          {alert.site_name && <span>{alert.site_name}</span>}
          {alert.acknowledged_at && (
            <span>
              Acknowledged {alert.acknowledged_by_name && 'by ' + alert.acknowledged_by_name} ·{' '}
              {formatDateTime(alert.acknowledged_at)}
            </span>
          )}
          {alert.silenced_until && new Date(alert.silenced_until) > new Date() && (
            <span>Silenced until {formatDateTime(alert.silenced_until)}</span>
          )}
          {alert.rule_name && <span>{alert.rule_name}</span>}
          {alert.threshold != null && (
            <span>
              {alert.value != null ? alert.value.toFixed(1) : '?'} / {alert.threshold}
            </span>
          )}
          <time title={formatDateTime(alert.fired_at)}>{timeAgo(alert.fired_at)}</time>
          {alert.resolved_at && (
            <span className="text-success/60">resolved {timeAgo(alert.resolved_at)}</span>
          )}
        </div>
        <ToIncident alert={alert} />
<IncidentNotes alert={alert} />
      </div>

      {canWrite(user) && alert.status === 'firing' && !alert.acknowledged_at && (
        <Button
          variant="outline"
          size="sm"
          className="h-7 text-xs"
          onClick={() => onAcknowledge(alert)}
        >
          Acknowledge
        </Button>
      )}

      {canWrite(user) && alert.status === 'firing' && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="sm" className="h-7 text-xs">
              <BellOff className="h-3 w-3 mr-1" />
              Silence
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem onClick={() => onSilence(alert, 15)}>15 min</DropdownMenuItem>
            <DropdownMenuItem onClick={() => onSilence(alert, 60)}>1 hour</DropdownMenuItem>
            <DropdownMenuItem onClick={() => onSilence(alert, 240)}>4 hours</DropdownMenuItem>
            <DropdownMenuItem onClick={() => onSilence(alert, 480)}>8 hours</DropdownMenuItem>
            <DropdownMenuItem onClick={() => onSilence(alert, 1440)}>24 hours</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </div>
  )
}

export type AlertFilters = Pick<
  AlertsFilterParams,
  'q' | 'severity' | 'acknowledged' | 'order' | 'device_id'
> & { history?: boolean; maintenance?: boolean }

function ToIncident({ alert }: { alert: AlertEvent }) {
  if (!alert.incident_id) return null
  return (
    <Link to="/tenants/$tenantId/incidents/$incidentId" params={{ tenantId: alert.tenant_id, incidentId: alert.incident_id }}
      className="mt-1 inline-block text-xs text-accent hover:underline">
      Open incident
    </Link>
  )
}

export function AlertsPage({
  filters = {},
  change,
}: {
  filters?: AlertFilters
  change?: (patch: AlertFilters) => void
}) {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const { history, maintenance, ...criteria } = filters
  const tab = maintenance ? 'maintenance' : history ? 'history' : 'active'
  const severity = filters.severity
  const filtered = !!(
    severity ||
    filters.q ||
    filters.device_id ||
    filters.acknowledged !== undefined
  )
  const [selected, setSelected] = useState<string[]>([])
  const [page, setPage] = useState(1)

  // A super admin with no organization chosen sees the alerts of all of them.
  const { selectedTenantId } = useUIStore()

  const tenantId = isSuperAdmin(user) ? (selectedTenantId ?? '') : (user?.tenant_id ?? '')

  const everywhere = isSuperAdmin(user) && !tenantId

  const params: AlertsFilterParams = {
    page,
    per_page: 50,
    ...criteria,
    status: maintenance ? 'maintenance' : history ? undefined : 'firing',
  }
  const {
    data: alertsData,
    isLoading,
    isError,
    refetch,
    dataUpdatedAt,
  } = useQuery({
    queryKey: ['alerts', tenantId, params],
    queryFn: () => everywhere ? alertsApi.getFleetAlerts(params) : alertsApi.getAlerts(tenantId, params),
    enabled: everywhere || !!tenantId,
    refetchInterval: 30_000,
  })

  const acknowledgeMutation = useMutation({
    mutationFn: (alert: AlertEvent) => alertsApi.acknowledgeAlert(alert.tenant_id, alert.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['alerts'] })
      void queryClient.invalidateQueries({ queryKey: ['alert-active-count'] })
      toast({ title: 'Alert acknowledged' })
    },
    onError: () => toast({ title: 'Failed to acknowledge', variant: 'destructive' }),
  })

  const silenceMutation = useMutation({
    mutationFn: ({ alert, minutes }: { alert: AlertEvent; minutes: number }) =>
      alertsApi.silenceAlert(alert.tenant_id, alert.id, minutes),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['alerts'] })
      void queryClient.invalidateQueries({ queryKey: ['alert-active-count'] })
      toast({ title: 'Alert silenced' })
    },
    onError: () => toast({ title: 'Failed to silence', variant: 'destructive' }),
  })

  const alerts = alertsData?.items ?? []
  const total = alertsData?.total ?? 0
  const targets = alerts.filter(
    (a) => selected.includes(a.id) && !a.acknowledged_at && a.status === 'firing',
  )
  const bulk = useMutation({
    mutationFn: async () => {
      const refused: string[] = []
      for (const target of targets) {
        try {
          await alertsApi.acknowledgeAlert(target.tenant_id, target.id)
          setSelected((ids) => ids.filter((id) => id !== target.id))
        } catch {
          refused.push((target.device_hostname ?? target.device_id) + (target.tenant_name ? ` (${target.tenant_name})` : ''))
        }
      }
      return { refused, done: targets.length - refused.length }
    },
    onSuccess: ({ refused, done }) => toast(refused.length
      ? { title: `${done} acknowledged. Not acknowledged: ${refused.join(', ')}.`, variant: 'destructive' }
      : { title: 'Selected alerts acknowledged' }),
    onSettled: () => {
      for (const key of ['alerts', 'alert-active-count', 'workspace-active'])
        void queryClient.invalidateQueries({ queryKey: [key] })
    },
  })
  if (!tenantId && !everywhere) return null

  const beyond = everywhere && total > FLEET_ROWS
  const totalPages = Math.ceil((beyond ? FLEET_ROWS : total) / 50)

  return (
    <div className="space-y-4 w-full min-w-0">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <PageHeader>Alerts</PageHeader>
        </div>
      </div>

      {isError && (
        <p role="alert" className="text-error">
          Couldn’t load {tab === 'active' ? 'active alerts' : maintenance ? 'maintenance alerts' : 'alert history'}.
          {alerts.length > 0 &&
            ' Showing previous results from ' + formatDateTime(dataUpdatedAt) + '.'}{' '}
          <button className="underline" onClick={() => refetch()}>
            Retry
          </button>
        </p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <form
          className="flex min-w-0 flex-[1_1_19rem] items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            change?.({
              q: String(new FormData(e.currentTarget).get('q') ?? '').trim() || undefined,
            })
          }}
        >
          <Input
            type="search"
            className="min-w-0"
            name="q"
            aria-label="Device, site, rule or message"
            placeholder="Device, site, rule or message"
            maxLength={120}
            defaultValue={filters.q}
          />
          <Button type="submit" size="sm" variant="outline">
            Search
          </Button>
        </form>
        <Select
          value={severity || 'all'}
          onValueChange={(v) => change?.({ severity: v === 'all' ? undefined : v })}
        >
          <SelectTrigger aria-label="Severity" className="w-36 h-8 text-xs">
            <SelectValue placeholder="All severities" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All severities</SelectItem>
            <SelectItem value="critical">Critical</SelectItem>
            <SelectItem value="warning">Warning</SelectItem>
            <SelectItem value="info">Info</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={String(filters.acknowledged ?? 'all')}
          onValueChange={(v) => change?.({ acknowledged: v === 'all' ? undefined : v === 'true' })}
        >
          <SelectTrigger aria-label="Acknowledgement" className="w-48">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Any acknowledgement</SelectItem>
            <SelectItem value="false">Unacknowledged</SelectItem>
            <SelectItem value="true">Acknowledged</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={filters.order ?? 'newest'}
          onValueChange={(v) => change?.({ order: v === 'newest' ? undefined : v })}
        >
          <SelectTrigger aria-label="Sort alerts" className="w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="newest">Newest first</SelectItem>
            <SelectItem value="oldest">Oldest first</SelectItem>
            <SelectItem value="severity">Severity</SelectItem>
            <SelectItem value="device">Device</SelectItem>
            <SelectItem value="upstream">Upstream</SelectItem>
          </SelectContent>
        </Select>
        {filtered && (
          <Button
            variant="outline"
            onClick={() =>
              change?.({
                q: undefined,
                device_id: undefined,
                severity: undefined,
                acknowledged: undefined,
              })
            }
          >
            Clear filters
          </Button>
        )}
        {!!targets.length && (
          <Button disabled={bulk.isPending} onClick={() => bulk.mutate()}>
            Acknowledge {targets.length} selected
          </Button>
        )}
      </div>

      <Tabs
        value={tab}
        onValueChange={(v) => {
          change?.({ maintenance: v === 'maintenance' || undefined, history: v === 'history' || undefined })
        }}
      >
        <TabsList>
          <TabsTrigger value="active">
            Active
            {tab === 'active' && total > 0 && (
              <span className="ml-2 bg-error/20 text-error text-xs px-1.5 rounded-full">
                {total}
              </span>
            )}
          </TabsTrigger>
          <TabsTrigger value="maintenance">Maintenance</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
        </TabsList>

        <TabsContent value="active" className="mt-3">
          {isLoading ? (
            <TableSkeleton />
          ) : isError && !alerts.length ? null : !alerts.length && total > 0 ? (
            <button onClick={() => setPage(1)}>This page is empty. Return to page 1</button>
          ) : alerts.length === 0 ? (
            <EmptyState
              icon={BellOff}
              title={filtered ? 'No matching active alerts' : 'No active alerts'}
              description={
                filtered
                  ? 'Clear the filters to see other alerts.'
                  : 'Check Maintenance for suppressed alerts.'
              }
            />
          ) : (
            <div className="rounded-lg border border-border bg-panel overflow-hidden">
              {alerts.map((alert, i) => (
                <div key={alert.id}>
                  {filters.order === 'upstream' &&
                    (!i ||
                      (alert.upstream_id ?? alert.device_id) !==
                        (alerts[i - 1].upstream_id ?? alerts[i - 1].device_id)) && (
                      <h3 className="bg-elevated px-4 py-2 font-medium">
                        Dependency ·{' '}
                        {alert.upstream_name ?? alert.device_hostname ?? 'Unknown device'}
                      </h3>
                    )}
                  <AlertRow
                    alert={alert}
                    selection={
                      canWrite(user) &&
                      // An acknowledged alert keeps the space, so every row lines up.
                      (alert.acknowledged_at ? <span aria-hidden className="w-[13px]" /> : (
                        <input
                          type="checkbox"
                          aria-label={
                            'Select ' +
                            (alert.device_hostname ?? alert.device_id) +
                            ' ' +
                            alert.metric
                          }
                          checked={selected.includes(alert.id)}
                          disabled={
                            bulk.isPending ||
                            (selected.length >= 20 && !selected.includes(alert.id))
                          }
                          onChange={(e) =>
                            setSelected(
                              e.target.checked
                                ? [...selected, alert.id]
                                : selected.filter((id) => id !== alert.id),
                            )
                          }
                        />
                      ))
                    }
                    onAcknowledge={(alert) => acknowledgeMutation.mutate(alert)}
                    onSilence={(alert, minutes) => silenceMutation.mutate({ alert, minutes })}
                  />
                </div>
              ))}
            </div>
          )}
        </TabsContent>

        <TabsContent value={maintenance ? 'maintenance' : 'history'} className="mt-3">
          {isLoading ? (
            <TableSkeleton />
          ) : isError && !alerts.length ? null : !alerts.length && total > 0 ? (
            <button onClick={() => setPage(1)}>This page is empty. Return to page 1</button>
          ) : alerts.length === 0 ? (
            <EmptyState
              icon={BellOff}
              title={maintenance ? 'No alerts under maintenance' : 'No alert history'}
              description={maintenance ? 'Open alerts appear here during maintenance with suppression enabled.' : 'Alert events will appear here as they are triggered and resolved.'}
            />
          ) : (
            <div className="rounded-lg border border-border bg-panel overflow-hidden">
              {/* Table header */}
              <div className="hidden md:flex items-center gap-3 px-4 py-2 border-b border-border text-xs text-text-muted font-semibold">
                <span className="w-5" />
                <span className="w-20">Severity</span>
                <span className="w-28">Status</span>
                <span className="flex-1">Details</span>
                <span className="w-24">Fired</span>
                <span className="w-24">Resolved</span>
              </div>
              {alerts.map((alert) => (
                <div
                  key={alert.id}
                  className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2.5 border-b border-border/50 hover:bg-panel text-sm"
                >
                  <StatusIcon status={alert.status} />
                  <span className="w-20">
                    {alert.status === 'resolved' ? <span className="text-xs text-text-muted capitalize">{alert.severity}</span> : <Severity value={alert.severity} />}
                  </span>
                  <span
                    className={cn(
                      'w-28 text-xs capitalize',
                      alert.status === 'firing'
                        ? 'text-error'
                        : alert.status === 'resolved'
                          ? 'text-success'
                          : 'text-warning',
                    )}
                  >
                    {alert.status}
                  </span>
                  <div className="w-full min-w-0 md:flex-1 [overflow-wrap:anywhere]">
                    <span className="text-text-primary  block">
                      {alert.message ?? alert.metric ?? 'System alert'}
                    </span>
                    <span className="alert-context text-xs text-text-muted">
                      <DeviceLink tenantId={alert.tenant_id} deviceId={alert.device_id}>
                        {alert.device_hostname ?? alert.device_id.slice(0, 8)}
                      </DeviceLink>
                      {alert.tenant_name && <span className="text-text-secondary">{alert.tenant_name}</span>}
                      {alert.site_name && <span>{alert.site_name}</span>}
                      {alert.acknowledged_at && (
                        <span>
                          Acknowledged{' '}
                          {alert.acknowledged_by_name && 'by ' + alert.acknowledged_by_name} ·{' '}
                          {formatDateTime(alert.acknowledged_at)}
                        </span>
                      )}
                      {alert.silenced_until && new Date(alert.silenced_until) > new Date() && (
                        <span>Silenced until {formatDateTime(alert.silenced_until)}</span>
                      )}
                      {alert.rule_name && <span>{alert.rule_name}</span>}
                    </span>
                    <ToIncident alert={alert} />
<IncidentNotes alert={alert} />
                  </div>
                  <span className="w-full md:w-24 text-xs text-text-muted">
                    <span className="md:hidden">Fired </span>
                    {formatDateTime(alert.fired_at)}
                  </span>
                  <span className="w-full md:w-24 text-xs text-text-muted">
                    <span className="md:hidden">Resolved </span>
                    {alert.resolved_at ? formatDateTime(alert.resolved_at) : '—'}
                  </span>
                </div>
              ))}
            </div>
          )}
        </TabsContent>
      </Tabs>

      {/* Pagination */}
      {totalPages > 1 && (
        <div className="flex items-center justify-between flex-wrap gap-2 pt-2">
          <span className="text-xs text-text-muted">
            {total} alert{total !== 1 ? 's' : ''} total
            {beyond && '. The first 1,000 can be paged. Filter or choose an organization to see the rest.'}
          </span>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              className="h-7"
              disabled={page <= 1}
              onClick={() => {
                setSelected([])
                setPage(page - 1)
              }}
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </Button>
            <span className="text-xs text-text-secondary">
              {page} / {totalPages}
            </span>
            <Button
              variant="outline"
              size="sm"
              className="h-7"
              disabled={page >= totalPages}
              onClick={() => {
                setSelected([])
                setPage(page + 1)
              }}
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
