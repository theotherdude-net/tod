import { isAxiosError } from 'axios'
import { counted, formatDateTime, relativeTime } from '@/lib/utils'
import { NativeSelect } from '@/components/ui/native-select'
import { PageHeader } from '@/components/ui/page-header'
import { Capacity } from './Capacity'
import { activity, backupStates, backupWord, fileCheck, overnight } from './data'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import {
  CheckCircle2,
  CircleDashed,
  Clock,
  FileX,
  PauseCircle,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { api, configHistoryApi } from '@/lib/api'
import { useAuth, isSuperAdmin, isTenantAdmin } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { getErrorMessage } from '@/lib/errors'
import { Dialog, DialogContent, DialogTitle, DialogDescription } from '@/components/ui/dialog'

interface Device {
  id: string
  hostname: string
  status: string
  device_type: string
  upstream_id: string | null
  last_seen: string | null
  sample_at: string | null
  coverage: string
  backup: string
  backup_at: string | null
  backup_failed_at: string | null
  verified_at: string | null
  encryption_tier: number | null
  enabled: boolean
  cron: string
  drift: string
  snapshot_id: string | null
  snapshot_at: string | null
  config_approved_at: string | null
  offline_at: string | null
  active: number | null
  site_id: string | null
}
type Fleet = { devices: Device[]; incidents: { root: string; members: string[] }[]; as_of: string }
type History = { device_id: string; at: string; activity: string }
type Counts = { id: string; changes: number; backups: number }
const symbols = [CircleDashed, Clock, XCircle, FileX, PauseCircle, CheckCircle2]
type Detail =
  | { kind: 'timeline'; members: string[] }
  | { kind: 'dependency' | 'baseline'; device: Device }
const tabs = [
  'Incidents',
  'Monitoring coverage',
  'Backup health',
  'Configuration drift',
  'Dependencies',
] as const
const SHOWN = 50
const panel = 'overflow-hidden rounded-lg border border-border bg-panel'
const action = 'font-medium text-accent hover:underline disabled:opacity-50'
/** The server's own reason, or what to try when it gave none. */
const reason = (err: unknown, otherwise: string) =>
  isAxiosError(err) && typeof err.response?.data?.detail === 'string' ? err.response.data.detail : otherwise
const when = (s: string | null) => (s ? formatDateTime(s) : '—')
function state(text: string) {
  const ok = ['Matches', 'Current'].includes(text)
  return (
    <span
      className={
        ok
          ? 'text-success'
          : text === 'File check failed' || text === 'Failed' || text === 'Changed'
            ? 'text-error'
            : 'text-warning'
      }
    >
      {text}
    </span>
  )
}
function Symbol({ state }: { state: string }) {
  const Icon = symbols[backupStates.indexOf(state)]
  return Icon ? <Icon size={14} aria-hidden="true" className="shrink-0" /> : null
}
export function FleetHealth() {
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const tenant = isSuperAdmin(user) ? selected : user?.tenant_id
  const allowed = isTenantAdmin(user)
  return (
    <>
      <PageHeader>Fleet health</PageHeader>
      {!allowed ? <p role="alert" className="mt-2 text-text-secondary">Fleet health requires administrator access.</p>
        : tenant ? <Workspace key={tenant} tenant={tenant} />
          : <p className="mt-2 text-text-secondary">Select an organization in the header to open its fleet health.</p>}
    </>
  )
}

function Workspace({ tenant }: { tenant: string }) {
  const base = '/api/tenants/' + tenant + '/operations'
  const [tab, setTab] = useState<(typeof tabs)[number]>('Incidents')
  const [filter, setFilter] = useState('')
  const [limit, setLimit] = useState(10)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [attention, setAttention] = useState(false)
  const [only, setOnly] = useState('')
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['operations', tenant, limit],
    queryFn: ({ signal }) =>
      api.get<Fleet>(base, { params: { minutes: limit }, signal }).then((r) => r.data),
    refetchInterval: 60000,
    retry: false,
  })
  const save = useMutation({
    mutationFn: ({ url, body }: { url: string; body?: object }) =>
      body ? api.put(base + url, body) : api.post(base + url),
    onSuccess: (_, v) => {
      toast.success(
        v.body
          ? 'Dependency saved'
          : v.url.includes('/verify')
            ? 'Both backup files opened successfully'
            : 'Baseline approved',
      )
      setDetail(null)
      void queryClient.invalidateQueries({ queryKey: ['operations', tenant] })
    },
    onError: (err, v) => {
      toast.error(
        reason(err, v.url.endsWith('/verify')
          ? 'File check failed. Check OpenBao and backup storage.'
          : 'Action failed. Refresh and check your selection.'),
      )
      void queryClient.invalidateQueries({ queryKey: ['operations', tenant] })
    },
  })
  const fleet = query.data
  const since = fleet && overnight(new Date(fleet.as_of))
  const counts = useQuery({
    queryKey: ['operations', tenant, 'activity', since?.getTime()],
    queryFn: ({ signal }) =>
      api
        .get<{
          devices: Counts[]
        }>(base + '/activity', { params: { since: since!.toISOString() }, signal })
        .then((r) => new Map(r.data.devices.map((d) => [d.id, d]))),
    enabled: tab === 'Backup health' && !!since,
    refetchInterval: 60000,
    retry: false,
  })
  const devices = fleet?.devices ?? []
  const byId = new Map(devices.map((d) => [d.id, d]))
  const routers = devices.filter((d) => d.device_type === 'routeros')
  const blind = devices.filter((d) => d.coverage !== 'Current')
  const issues = (d: Device) => d.backup !== 'Current' || d.encryption_tier !== 2
  const matches = (d: Device) => d.hostname.toLowerCase().includes(filter.trim().toLowerCase())
  const backup = tab === 'Backup health'
  const drift = tab === 'Configuration drift'
  const coverage = tab === 'Monitoring coverage'
  const rows = (backup || drift ? routers : devices).filter(
    (d) =>
      matches(d) &&
      (!attention ||
        (backup
          ? issues(d)
          : drift
            ? d.drift !== 'Matches'
            : coverage
              ? d.coverage !== 'Current'
              : !d.upstream_id)),
  )
  const shown = backup
    ? rows
        .filter((d) => !only || d.backup === only)
        .sort((a, b) => backupStates.indexOf(a.backup) - backupStates.indexOf(b.backup))
    : rows
  const incidents = (fleet?.incidents ?? []).filter((i) =>
    i.members.some((id) => matches(byId.get(id)!)),
  )
  const name = (d: Device) => (
    <Link
      className="font-medium text-accent hover:underline"
      to="/tenants/$tenantId/devices/$deviceId"
      params={{ tenantId: tenant, deviceId: d.id }}
    >
      {d.hostname}
    </Link>
  )
  const timeline = (members: string[]) => (
    <button className={action} onClick={() => setDetail({ kind: 'timeline', members })}>
      Timeline
    </button>
  )
  // How many need a look, shown on each tab.
  const review = {
    Incidents: fleet?.incidents.length ?? 0,
    'Monitoring coverage': blind.length,
    'Backup health': routers.filter(issues).length,
    'Configuration drift': routers.filter((d) => d.drift === 'Changed').length,
    Dependencies: 0,
  }
  function switchTab(t: (typeof tabs)[number]) {
    save.reset()
    setTab(t)
    setAttention(false)
    setOnly('')
    setFilter('')
  }
  return (
    <div className="space-y-4 text-sm">
      <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
        <p className="text-base text-text-secondary">
          What is down, unwatched, not backed up or changed.{fleet && ' As of ' + when(fleet.as_of) + '.'}
        </p>
        <Button size="sm" variant="secondary" disabled={query.isFetching}
          onClick={() => void queryClient.invalidateQueries({ queryKey: ['operations', tenant] })}>
          Refresh
        </Button>
      </div>
      {query.isError && (
        <p role="alert">
          {getErrorMessage(query.error, 'Fleet health did not load.')}{fleet && ' Showing the last answer.'}{' '}
          <Button size="sm" variant="secondary" onClick={() => void query.refetch()}>Try again</Button>
        </p>
      )}
      {!fleet ? !query.isError && <p role="status" className="text-text-secondary">Loading devices…</p> : (
        <>
          <nav aria-label="Fleet Health views" className="place-tabs !mb-0">
            {tabs.map((t) => (
              <button
                key={t}
                type="button"
                aria-label={t}
                aria-description={review[t] ? review[t] + ' to review' : undefined}
                aria-pressed={tab === t}
                onClick={() => switchTab(t)}
              >
                {t}
                {review[t] > 0 && <span className="ml-1.5 tabular-nums text-warning">{review[t]}</span>}
              </button>
            ))}
          </nav>
          {backup && (
            <div role="group" aria-label="Backup states" className="flex flex-wrap gap-2">
              {backupStates.map((s) => (
                <button
                  key={s}
                  className={'rounded-full px-3 py-1 ' + (only === s ? 'bg-accent text-primary-foreground' : 'bg-elevated text-text-secondary hover:text-text-primary')}
                  aria-pressed={only === s}
                  onClick={() => setOnly(only === s ? '' : s)}
                >
                  {backupWord(s) + ' ' + routers.filter((d) => d.backup === s).length}
                </button>
              ))}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-4">
            <Input
              className="max-w-64"
              placeholder="Find a device"
              aria-label="Find a device"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            {coverage && (
              <label>
                Stale after{' '}
                <NativeSelect
                  value={limit}
                  onChange={(e) => setLimit(Number(e.target.value))}
                >
                  {[2, 5, 10, 15, 30, 60, 360, 1440].map((m) => (
                    <option key={m} value={m}>
                      {m} min
                    </option>
                  ))}
                </NativeSelect>
              </label>
            )}
            {tab !== 'Incidents' && (
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={attention}
                  onChange={(e) => setAttention(e.target.checked)}
                />
                {tab === 'Dependencies' ? 'Unassigned only' : 'Needs review'}
              </label>
            )}
          </div>
          {tab === 'Incidents' ? (
            <>
              <p className="text-text-secondary">
                Live offline alerts grouped by confirmed upstream paths within five minutes. Review{' '}
                <Link className={action} to="/alerts">
                  all alerts
                </Link>{' '}
                for other failures.
              </p>
              {!incidents.length && (
                <p className="text-text-secondary">{filter ? 'No matching incidents.' : 'Nothing is offline.'}</p>
              )}
              {incidents.length > 0 && (
                <ul className={'divide-y divide-border-subtle ' + panel}>
                  {incidents.slice(0, SHOWN).map((i) => {
                    const root = byId.get(i.root)!
                    const sites = new Set(i.members.map((id) => byId.get(id)?.site_id).filter(Boolean))
                    return (
                      <li key={i.root} className="px-6 py-3.5">
                        <div className="flex flex-wrap items-center justify-between gap-3">
                          <h2 className="text-sm font-normal">
                            {name(root)}{' '}
                            <span className="ml-1 text-error">{i.members.length > 1 ? 'Probable upstream outage' : 'Offline'}</span>
                          </h2>
                          {timeline(i.members)}
                        </div>
                        <p className="mt-0.5 text-text-secondary">
                          Since {when(root.offline_at)}. {counted(i.members.length, 'device', 'devices')} affected
                          {sites.size > 0 && ` at ${counted(sites.size, 'site', 'sites')}`}. Last backup {root.backup_at ? when(root.backup_at) : 'never'}.
                        </p>
                        {i.members.length > 1 && (
                          <details className="mt-1">
                            <summary className="cursor-pointer">Affected devices</summary>
                            <div className="mt-2 flex flex-wrap gap-4">
                              {i.members.map((id) => <span key={id}>{name(byId.get(id)!)}</span>)}
                            </div>
                          </details>
                        )}
                      </li>
                    )
                  })}
                </ul>
              )}
              {incidents.length > SHOWN && <More of={incidents.length} />}
            </>
          ) : (
            <>
              <p className="text-text-secondary">
                {backup
                  ? 'RouterOS only. Times are local. Schedules use UTC. Check files opens both stored files of the latest backup and applies nothing.'
                  : drift
                    ? 'Compare the latest collected RouterOS snapshot with the approved baseline. Approval never changes the router.'
                    : coverage
                      ? 'Latest UniFi, health, interface or SNMP sample in the past 24 hours. Choose a threshold longer than the polling interval.'
                      : 'Only assign confirmed upstream paths. Removing a relationship stops grouping future incidents.'}
              </p>
              {backup && counts.isError && (
                <p role="alert" className="text-warning">
                  Changes and backups since {when(since!.toISOString())} could not be counted.
                  Backup states are not affected.
                </p>
              )}
              <div className={panel + ' overflow-x-auto'}>
                <table className="w-full text-left max-md:block [&>tbody]:max-md:block">
                  <thead className="text-text-muted max-md:sr-only">
                    <tr>
                      {[
                        'Device',
                        ...(backup
                          ? ['Backup', 'Captured', 'Files checked', 'Schedule']
                          : drift
                            ? ['Baseline status', 'Latest snapshot', 'Approved']
                            : coverage
                              ? ['Coverage', 'Last contact', 'Last sample']
                              : ['Upstream', 'Assignment']),
                        backup ? 'Since ' + when(since!.toISOString()) : 'Activity',
                      ].map((h) => (
                        <th key={h} scope="col" className="px-4 py-3 font-normal first:pl-6 last:pr-6">
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {shown.slice(0, SHOWN).map((d) => (
                      <tr
                        key={d.id}
                        className="border-t border-border-subtle align-top max-md:block max-md:px-6 max-md:py-3 md:[&>td]:px-4 md:[&>td]:py-3 md:[&>td:first-child]:pl-6 md:[&>td:last-child]:pr-6 [&>td]:max-md:block max-md:[&>td[data-label]]:mt-1 max-md:[&>td[data-label]]:before:mr-2 max-md:[&>td[data-label]]:before:text-text-muted max-md:[&>td[data-label]]:before:content-[attr(data-label)]"
                      >
                        <td>
                          {name(d)}
                          <div className="text-text-muted">
                            {d.status}{!!d.active && ', ' + counted(d.active, 'alert', 'alerts')}
                          </div>
                        </td>
                        {backup ? (
                          <>
                            <td data-label="Backup">
                              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                                <Symbol state={d.backup} />
                                {state(backupWord(d.backup))}
                              </span>
                              {d.backup === 'Failed' && (
                                <div>Attempt {when(d.backup_failed_at)}</div>
                              )}
                            </td>
                            <td data-label="Captured">
                              {d.backup_at ? when(d.backup_at) : 'Never'}
                              {d.backup_at && (
                                <div className="text-text-muted">{relativeTime(d.backup_at)}</div>
                              )}
                            </td>
                            <td data-label="Files checked">
                              {fileCheck(d)}
                              {d.encryption_tier === 2 ? (
                                <div>
                                  <button
                                    disabled={save.isPending}
                                    className={action}
                                    onClick={() => save.mutate({ url: '/' + d.id + '/verify' })}
                                  >
                                    Check files
                                  </button>
                                </div>
                              ) : (
                                d.backup_at && (
                                  <div className="text-text-muted">
                                    This backup is not Transit-protected.
                                  </div>
                                )
                              )}
                            </td>
                            <td data-label="Schedule" className="whitespace-nowrap">
                              {d.enabled ? d.cron : 'Disabled'}
                            </td>
                          </>
                        ) : drift ? (
                          <>
                            <td data-label="Baseline">{state(d.drift)}</td>
                            <td data-label="Latest snapshot">
                              {when(d.snapshot_at)}
                              {d.snapshot_id && (
                                <div>
                                  <button
                                    className={action}
                                    onClick={() => setDetail({ kind: 'baseline', device: d })}
                                  >
                                    Review snapshot
                                  </button>
                                </div>
                              )}
                            </td>
                            <td data-label="Approved">{when(d.config_approved_at)}</td>
                          </>
                        ) : coverage ? (
                          <>
                            <td data-label="Coverage">{state(d.coverage)}</td>
                            <td data-label="Last contact">{when(d.last_seen)}</td>
                            <td data-label="Last sample">{when(d.sample_at)}</td>
                          </>
                        ) : (
                          <>
                            <td data-label="Upstream">
                              {d.upstream_id ? byId.get(d.upstream_id)?.hostname : 'Unassigned'}
                            </td>
                            <td>
                              <button
                                className={action}
                                onClick={() => setDetail({ kind: 'dependency', device: d })}
                              >
                                Edit upstream
                              </button>
                            </td>
                          </>
                        )}
                        <td>
                          {backup && <div>{activity(counts.data?.get(d.id), counts.status)}</div>}
                          {timeline([d.id])}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {!shown.length && (
                  <p className="px-6 py-4 text-text-secondary">
                    {backup && !routers.length ? 'No RouterOS devices in this organization.' : 'No matching devices.'}
                  </p>
                )}
              </div>
              {shown.length > SHOWN && <More of={shown.length} />}
            </>
          )}
          <Capacity asOf={fleet.as_of} tenant={tenant} devices={devices} />
        </>
      )}
      {detail && (
        <Dialog
          open
          onOpenChange={(open) => {
            if (!open && !save.isPending) {
              save.reset()
              setDetail(null)
            }
          }}
        >
          <DialogContent className="max-h-[90dvh] max-w-3xl overflow-y-auto">
            <DialogTitle>
              {detail.kind === 'timeline' ? 'Incident timeline' : detail.device.hostname}
            </DialogTitle>
            <DialogDescription>
              {detail.kind === 'timeline'
                ? 'Latest 200 events over 30 days, newest first.'
                : detail.kind === 'baseline'
                  ? 'Review this snapshot before setting a new baseline. This replaces any previous approval.'
                  : 'Choose the upstream device this device depends on.'}
            </DialogDescription>
            {detail.kind === 'timeline' ? (
              <Timeline tenant={tenant} members={detail.members} devices={byId} />
            ) : detail.kind === 'baseline' ? (
              <Review
                tenant={tenant}
                device={detail.device}
                busy={save.isPending}
                approve={() =>
                  save.mutate({
                    url: '/' + detail.device.id + '/baseline/' + detail.device.snapshot_id,
                  })
                }
              />
            ) : (
              <form
                className="flex flex-wrap gap-3"
                onSubmit={(e) => {
                  e.preventDefault()
                  save.mutate({
                    url: '/' + detail.device.id + '/dependency',
                    body: { upstream_id: new FormData(e.currentTarget).get('upstream') || null },
                  })
                }}
              >
                <NativeSelect
                  aria-label="Upstream device"
                  name="upstream"
                  className="max-w-full"
                  defaultValue={detail.device.upstream_id ?? ''}
                >
                  <option value="">Unassigned</option>
                  {devices
                    .filter((d) => d.id !== detail.device.id)
                    .map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.hostname}
                      </option>
                    ))}
                </NativeSelect>
                <Button disabled={save.isPending}>{save.isPending ? 'Saving…' : 'Save dependency'}</Button>
              </form>
            )}
            {save.isError && (
              <p role="alert" className="text-error text-sm">
                {reason(save.error, 'Could not save. Check for dependency loops or a newer snapshot.')}
              </p>
            )}
          </DialogContent>
        </Dialog>
      )}
    </div>
  )
}

const More = ({ of }: { of: number }) => (
  <p className="text-text-muted">Showing {SHOWN} of {of.toLocaleString('en-US')}. Type part of a name to find the others.</p>
)

function Timeline({
  tenant,
  members,
  devices,
}: {
  tenant: string
  members: string[]
  devices: Map<string, Device>
}) {
  const q = useQuery({
    queryKey: ['operations', tenant, 'history', members],
    queryFn: ({ signal }) =>
      api
        .post<
          History[]
        >('/api/tenants/' + tenant + '/operations/timeline', { devices: members }, { signal })
        .then((r) => r.data),
    gcTime: 0,
    retry: false,
  })
  if (q.isError) return <p role="alert">{getErrorMessage(q.error, 'The timeline did not load.')}</p>
  if (!q.data) return <p>Loading…</p>
  if (!q.data.length) return <p>No recorded activity.</p>
  return (
    <ol>
      {q.data.map((e, i) => (
        <li
          key={i}
          className="grid gap-1 border-t border-border-subtle py-3 text-sm sm:grid-cols-3"
        >
          <span className="text-text-muted">{when(e.at)}</span>
          <strong>{devices.get(e.device_id)?.hostname}</strong>
          <span>{e.activity}</span>
        </li>
      ))}
    </ol>
  )
}

function Review({
  tenant,
  device,
  busy,
  approve,
}: {
  tenant: string
  device: Device
  busy: boolean
  approve: () => void
}) {
  const q = useQuery({
    queryKey: ['snapshot-review', tenant, device.id, device.snapshot_id],
    queryFn: () => configHistoryApi.getSnapshot(tenant, device.id, device.snapshot_id!),
    gcTime: 0,
    retry: false,
  })
  if (q.isError) return <p role="alert">{getErrorMessage(q.error, 'The snapshot did not load. Refresh and try again.')}</p>
  if (!q.data) return <p>Opening snapshot…</p>
  return (
    <>
      <pre className="max-h-80 overflow-auto rounded-lg bg-elevated p-4 font-mono text-xs">{q.data.config_text}</pre>
      <Button className="justify-self-start" onClick={approve} disabled={busy}>Approve as baseline</Button>
    </>
  )
}
