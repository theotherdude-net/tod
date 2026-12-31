import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { DeviceLink } from '@/components/ui/device-link'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { getErrorMessage } from '@/lib/errors'
import { firmwareApi } from '@/lib/firmwareApi'
import { cn, counted, formatDateTime } from '@/lib/utils'
import { ACTIVE, cancelled, upgradeColor, upgradeWord } from './upgradeWords'

export type Shown = { job: string } | { group: string }

/** The newest live message about these upgrades. The status itself always comes from the server's record. */
function useNews(jobs: string[], refetch: () => void) {
  const [news, setNews] = useState<string | null>(null)
  const ids = jobs.join()
  useEffect(() => {
    const hear = (e: Event) => {
      const { job_id, message } = (e as CustomEvent<{ job_id?: string; message?: string }>).detail
      if (!job_id || !ids.split(',').includes(job_id)) return
      setNews(message ?? null)
      refetch()
    }
    window.addEventListener('firmware-progress', hear)
    return () => window.removeEventListener('firmware-progress', hear)
  }, [ids, refetch])
  return news
}

function useChange(tenantId: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (change: () => Promise<unknown>) => change(),
    onSettled: () => {
      for (const key of ['upgrade-job', 'rollout-status', 'upgrade-jobs']) void client.invalidateQueries({ queryKey: [key, tenantId] })
    },
  })
}

function NotLoaded({ error, retry }: { error: unknown; retry: () => void }) {
  return (
    <p role="alert">
      {getErrorMessage(error, 'The progress did not load.')} <Button size="sm" variant="secondary" onClick={retry}>Try again</Button>
    </p>
  )
}

const STEPS = ['downloading', 'uploading', 'rebooting', 'verifying', 'completed'] as const

function OneUpgrade({ tenantId, jobId }: { tenantId: string; jobId: string }) {
  const { data: job, error, refetch } = useQuery({
    queryKey: ['upgrade-job', tenantId, jobId],
    queryFn: () => firmwareApi.getUpgradeJob(tenantId, jobId),
    refetchInterval: q => (['completed', 'failed'].includes(q.state.data?.status ?? '') ? false : 15_000),
  })
  const news = useNews([jobId], refetch)
  const change = useChange(tenantId)
  if (error && !job) return <NotLoaded error={error} retry={() => void refetch()} />
  if (!job) return <p role="status">Loading…</p>
  const at = STEPS.findIndex(s => s === job.status)
  return (
    <>
      <p>
        <DeviceLink tenantId={tenantId} deviceId={job.device_id}>{job.device_hostname ?? job.device_id.slice(0, 8)}</DeviceLink>{' '}
        to RouterOS {job.target_version}
      </p>
      <p role="status" className={cn('text-lg font-semibold', upgradeColor(job))}>{upgradeWord(job)}</p>
      {at >= 0 && (
        <div className="flex gap-1" aria-hidden>
          {STEPS.map((step, i) => <span key={step} className={cn('h-1.5 flex-1 rounded-full', i <= at ? 'bg-accent' : 'bg-elevated')} />)}
        </div>
      )}
      {job.status === 'scheduled' && job.scheduled_at && <p>Starts {formatDateTime(job.scheduled_at)}</p>}
      {news && ACTIVE.includes(job.status) && <p className="text-text-secondary">{news}</p>}
      {job.error_message && !cancelled(job) && <p className="[overflow-wrap:anywhere]">{job.error_message}</p>}
      {job.started_at && (
        <p className="text-text-muted">
          Started {formatDateTime(job.started_at)}{job.completed_at && `, ended ${formatDateTime(job.completed_at)}`}
        </p>
      )}
      {change.isError && <p role="alert" className="text-error">{getErrorMessage(change.error, 'That did not go through.')}</p>}
      {['pending', 'scheduled'].includes(job.status) && (
        <Button variant="destructive" disabled={change.isPending} onClick={async () => {
          if (await confirmAction('Cancel this upgrade?', job.device_hostname)) change.mutate(() => firmwareApi.cancelUpgrade(tenantId, jobId))
        }}>Cancel this upgrade</Button>
      )}
      {job.status === 'failed' && (
        <Button disabled={change.isPending} onClick={() => change.mutate(() => firmwareApi.retryUpgrade(tenantId, jobId))}>Try again</Button>
      )}
    </>
  )
}

function Rollout({ tenantId, group }: { tenantId: string; group: string }) {
  const { data: rollout, error, refetch } = useQuery({
    queryKey: ['rollout-status', tenantId, group],
    queryFn: () => firmwareApi.getRolloutStatus(tenantId, group),
    refetchInterval: q => {
      const d = q.state.data
      return d && d.completed + d.failed >= d.total ? false : 10_000
    },
  })
  const news = useNews(rollout?.jobs.map(j => j.id) ?? [], refetch)
  const change = useChange(tenantId)
  if (error && !rollout) return <NotLoaded error={error} retry={() => void refetch()} />
  if (!rollout) return <p role="status">Loading…</p>
  const { total, completed, paused, pending, current_device: current } = rollout
  const stopped = rollout.jobs.filter(cancelled).length
  const failed = rollout.failed - stopped
  const parts = [[completed, 'done'], [failed, 'failed'], [paused, 'paused'], [pending, 'waiting'], [stopped, 'cancelled']]
    .filter(([n]) => n).map(([n, word]) => n + ' ' + word)
  return (
    <>
      <p role="status">{counted(total, 'router', 'routers')}{parts.length > 0 && ': ' + parts.join(', ')}</p>
      <div className="flex h-1.5 overflow-hidden rounded-full bg-elevated" aria-hidden>
        <span className="bg-success" style={{ width: `${(100 * completed) / total}%` }} />
        <span className="bg-error" style={{ width: `${(100 * failed) / total}%` }} />
      </div>
      {current && <p>Upgrading {current} now.{news && <span className="text-text-secondary"> {news}</span>}</p>}
      {paused > 0 && (
        <p className="text-warning">
          {current ? 'Paused. The current router finishes first.' : 'Paused. Check any router that failed before you resume.'}
        </p>
      )}
      <ul className="max-h-64 divide-y divide-border-subtle overflow-y-auto border-y border-border-subtle">
        {rollout.jobs.map(job => (
          <li key={job.id} className="py-2.5 pr-3">
            <div className="flex items-center gap-3">
              <span className="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]">
                <DeviceLink tenantId={tenantId} deviceId={job.device_id}>{job.device_hostname ?? job.device_id.slice(0, 8)}</DeviceLink>
              </span>
              <span className={upgradeColor(job)}>{upgradeWord(job)}</span>
              {job.status === 'failed' && !cancelled(job) && !current && (
                <Button size="sm" variant="secondary" aria-label={'Try again on ' + job.device_hostname} disabled={change.isPending}
                  onClick={() => change.mutate(() => firmwareApi.retryUpgrade(tenantId, job.id))}>Try again</Button>
              )}
            </div>
            {job.error_message && !cancelled(job) && <p className="mt-0.5 text-text-secondary [overflow-wrap:anywhere]">{job.error_message}</p>}
          </li>
        ))}
      </ul>
      {change.isError && <p role="alert" className="text-error">{getErrorMessage(change.error, 'That did not go through.')}</p>}
      <div className="flex flex-wrap gap-2">
        {paused > 0 && !current && (
          <Button disabled={change.isPending} onClick={() => change.mutate(() => firmwareApi.resumeRollout(tenantId, group))}>Resume</Button>
        )}
        {pending > 0 && current && (
          <Button variant="secondary" disabled={change.isPending} onClick={() => change.mutate(() => firmwareApi.pauseRollout(tenantId, group))}>
            Pause after this router
          </Button>
        )}
        {pending + paused > 0 && (
          <Button variant="destructive" disabled={change.isPending} onClick={async () => {
            if (await confirmAction('Stop the rest? Routers already upgraded stay upgraded.')) change.mutate(() => firmwareApi.abortRollout(tenantId, group))
          }}>Stop the rest</Button>
        )}
      </div>
    </>
  )
}

export function UpgradeProgressModal({ tenantId, shown, onClose }: { tenantId: string; shown: Shown; onClose: () => void }) {
  return (
    <Dialog open onOpenChange={open => !open && onClose()}>
      <DialogContent className="max-h-[85dvh] max-w-lg overflow-y-auto">
        <DialogHeader><DialogTitle>Upgrade progress</DialogTitle></DialogHeader>
        <div className="space-y-4 text-sm">
          {'job' in shown ? <OneUpgrade tenantId={tenantId} jobId={shown.job} /> : <Rollout tenantId={tenantId} group={shown.group} />}
        </div>
      </DialogContent>
    </Dialog>
  )
}
