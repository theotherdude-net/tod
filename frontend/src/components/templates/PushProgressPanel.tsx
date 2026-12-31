/**
 * PushProgressPanel -- real-time per-device push status display.
 * Polls the push status API every 3 seconds until all devices
 * reach a terminal state (committed/reverted/failed).
 */

import { api } from '@/lib/api'
import { useAuth, canWrite } from '@/lib/auth'
import { confirmAction } from '@/components/ui/confirm-action'
import { Button } from '@/components/ui/button'
import { useMutation, useQuery } from '@tanstack/react-query'
import { CheckCircle, XCircle, AlertTriangle, Loader2, Clock } from 'lucide-react'
import { templatesApi, type PushJob } from '@/lib/templatesApi'
import { cn, counted, formatDateTime } from '@/lib/utils'
import { getErrorMessage } from '@/lib/errors'
import { DeviceLink } from '@/components/ui/device-link'

interface PushProgressPanelProps {
  tenantId: string
  rolloutId: string
  onClose: () => void
}

const STATUS_CONFIG: Record<string, { icon: typeof Clock; color: string; label: string }> = {
  paused: { icon: Clock, color: 'text-warning', label: 'Paused' },
  aborted: { icon: XCircle, color: 'text-warning', label: 'Stopped' },
  pending: { icon: Clock, color: 'text-text-muted', label: 'Waiting' },
  pushing: { icon: Loader2, color: 'text-info', label: 'Pushing' },
  committed: { icon: CheckCircle, color: 'text-success', label: 'Done' },
  reverted: { icon: AlertTriangle, color: 'text-warning', label: 'Rolled back' },
  failed: { icon: XCircle, color: 'text-error', label: 'Failed' },
}

function rolloutStopped(jobs: PushJob[]): boolean {
  return jobs.length > 0 && jobs.every(j => j.status !== 'pending' && j.status !== 'pushing')
}

function ExportDiff({ url }: { url: string }) {
  const result = useQuery({
    queryKey: ['push-comparison', url],
    queryFn: () => api.get<{ diff: string }>(url).then(r => r.data.diff),
    enabled: false, retry: false, gcTime: 0,
  })
  return <details onToggle={e => {
    if (e.currentTarget.open && !result.data && !result.isFetching) void result.refetch()
  }}>
    <summary className="text-sm">Compare compact exports</summary>
    <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all text-sm">
      {result.isError ? 'Comparison unavailable. Verify on the device.' : result.data ?? 'Comparing…'}
    </pre>
  </details>
}

export function PushProgressPanel({ tenantId, rolloutId, onClose }: PushProgressPanelProps) {
  const {user} = useAuth()
  const { data, refetch, isError } = useQuery({
    queryKey: ['push-status', tenantId, rolloutId],
    queryFn: () => templatesApi.pushStatus(tenantId, rolloutId),
    refetchInterval: (query) => {
      const jobs = query.state.data?.jobs ?? []
      return rolloutStopped(jobs) ? false : 3000
    },
  })

  const jobs = data?.jobs ?? []
  const total = jobs.length
  const committed = jobs.filter((j) => j.status === 'committed').length
  const failed = jobs.filter((j) => j.status === 'failed').length
  const reverted = jobs.filter((j) => j.status === 'reverted').length
  const pending = jobs.filter((j) => j.status === 'pending').length
  const paused = jobs.filter(j => j.status === 'paused').length
  const aborted = jobs.filter(j => j.status === 'aborted').length
  const control = useMutation({
    mutationFn: (action: 'pause' | 'resume' | 'abort') => templatesApi.controlPush(tenantId, rolloutId, action),
    onSettled: () => void refetch(),
  })
  const stopped = rolloutStopped(jobs)
  const hasFailed = failed > 0 || reverted > 0

  // Progress percentage
  const completedCount = committed + failed + reverted + aborted
  const progressPct = total > 0 ? Math.round((completedCount / total) * 100) : 0

  return (
    <div className="space-y-4">
      {/* Summary */}
      <div className="flex items-center justify-between">
        <div className="text-sm text-text-muted">
          {completedCount} / {total} devices
        </div>
      </div>

      {/* Progress bar */}
      <div className="h-2 bg-elevated/50 rounded-full overflow-hidden">
        <div
          className={cn(
            'h-full transition-all duration-500 rounded-full',
            hasFailed ? 'bg-error' : 'bg-success',
          )}
          style={{ width: `${progressPct}%` }}
        />
      </div>

      {/* Status message */}
      {stopped && !hasFailed && !paused && !aborted && (
        <div className="text-sm text-success bg-success/10 rounded-lg px-3 py-2">
          The push finished on all {counted(committed, 'device', 'devices')}.
        </div>
      )}

      {paused > 0 && (
        <div className="text-sm text-warning bg-warning/10 rounded-lg px-3 py-2">
          Paused: {failed} failed, {reverted} rolled back, {paused} waiting. A device already running finishes first.
        </div>
      )}

      {stopped && hasFailed && !paused && !aborted && (
        <div className="text-sm text-error bg-error/10 rounded-lg px-3 py-2">
          Finished with problems: {failed} failed and {reverted} rolled back, out of {counted(total, 'device', 'devices')}.
        </div>
      )}

      {aborted > 0 && <p>{aborted} stopped, {committed} done, {failed + reverted} failed or rolled back</p>}
      {(isError || control.isError) && <p role="alert" className="text-sm">{getErrorMessage(control.error, 'The progress did not load.')} <Button size="sm" variant="secondary" onClick={() => void refetch()}>Refresh</Button></p>}
      <div className="flex flex-wrap gap-2">
        {canWrite(user) && pending > 0 && <Button disabled={control.isPending} onClick={() => control.mutate('pause')}>Pause</Button>}
        {canWrite(user) && stopped && paused > 0 && <Button disabled={control.isPending} onClick={() => control.mutate('resume')}>Resume {paused} remaining</Button>}
        {canWrite(user) && pending + paused > 0 && <Button variant="destructive" disabled={control.isPending} onClick={async () => {
          if (await confirmAction('Stop the rest of this push? Running and finished devices are unaffected.')) control.mutate('abort')
        }}>Stop the rest</Button>}
      </div>
      {/* Per-device list */}
      <div className="space-y-1">
        {jobs.map((job) => {
          const config = STATUS_CONFIG[job.status] ?? STATUS_CONFIG.pending
          const Icon = config.icon

          return (
            <div
              key={job.device_id}
              className="flex items-center gap-3 rounded-lg border border-border/50 bg-panel/50 px-3 py-2"
            >
              <Icon
                className={cn(
                  'h-4 w-4 flex-shrink-0',
                  config.color,
                  job.status === 'pushing' && 'animate-spin',
                )}
              />
              <div className="flex-1 min-w-0">
                <div className="text-sm text-text-primary truncate"><DeviceLink tenantId={tenantId} deviceId={job.device_id}>{job.hostname}</DeviceLink></div>
                {canWrite(user) && job.status === 'committed' &&
                  <ExportDiff url={`/api/tenants/${tenantId}/templates/push-status/${rolloutId}/diff/${job.device_id}`} />}
                {job.error_message && (
                  <div className="mt-0.5 text-sm text-error [overflow-wrap:anywhere]">{job.error_message}</div>
                )}
              </div>
              <div className="flex items-center gap-2 flex-shrink-0">
                <span className={cn('text-sm px-1.5 py-0.5 rounded', config.color, 'bg-elevated/50')}>
                  {config.label}
                </span>
                {job.completed_at && (
                  <span className="text-sm text-text-muted">{formatDateTime(job.completed_at)}</span>
                )}
              </div>
            </div>
          )
        })}
      </div>

      {stopped && (
        <div className="flex justify-end pt-2">
          <Button variant="secondary" onClick={onClose}>Close</Button>
        </div>
      )}
    </div>
  )
}
