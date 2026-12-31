import { counted, formatDateTime } from '@/lib/utils'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { confirmAction } from '@/components/ui/confirm-action'

import { bulkUrl, type Impact } from '@/hooks/useImpact'

/** The server's limit for one run. */
const MOST = 200

type Plan = { command?: string; path?: string; properties?: Record<string, string> }
type Step = {
  id: string
  name: string
  state: string
  evidence?: { before: unknown; after?: unknown; observed?: unknown }
}
/** What the server's states mean to a person. Anything newer than this list shows as sent. */
const RUN: Record<string, string> = {
  preview: 'Reading devices', reading: 'Reading devices', ready: 'Ready to run', queued: 'Running', running: 'Running',
  pausing: 'Pausing', paused: 'Paused', stopping: 'Stopping', cancelled: 'Stopped', finished: 'Finished',
  failed: 'Could not be prepared', expired: 'Expired',
}
const STEP: Record<string, string> = {
  waiting: 'waiting', pending: 'not run yet', reading: 'being read', running: 'running', success: 'done',
  verified: 'changed and checked', unchanged: 'already set', drift: 'changed since the review', missing: 'no longer here',
  impact_changed: 'dependencies changed',
}
type Run = { id: string; state: string; steps: Step[]; impact: Impact[]; plan: Plan }
export function GatewayImpact({
  impact,
  failed,
  ids,
}: {
  impact?: Impact[]
  failed?: boolean
  ids: string[]
}) {
  if (failed) return <p role="alert">Dependency check failed. Reopen this review to retry.</p>
  if (!impact) return <p role="status">Checking gateway dependencies…</p>
  if (!impact.length)
    return (
      <p className="text-sm text-text-muted">
        No downstream devices recorded. Unmapped paths may still be affected.
      </p>
    )
  return (
    <div className="rounded border border-warning p-3 text-sm space-y-1">
      <strong>Gateway interruption could cut off downstream devices.</strong>
      <p>Consider changing gateways separately, after their dependents. Recorded paths only.</p>
      {impact.map((g) => (
        <details key={g.id}>
          <summary>
            {g.name} · {g.count} downstream
          </summary>
          {g.affected.map((d) => (
            <div key={d.id}>
              {d.name}
              {ids.includes(d.id) ? ' · also selected' : ''}
            </div>
          ))}
          {g.count > 50 && <p>First 50 shown</p>}
        </details>
      ))}
    </div>
  )
}

function Output({ url, failed }: { url: string; failed: boolean }) {
  const result = useQuery({
    queryKey: ['bulk-output', url],
    queryFn: () => api.get<{ output?: string; error?: string }>(url).then((r) => r.data),
    enabled: false,
    retry: false,
    gcTime: 0,
  })
  if (result.data)
    return failed ? (
      <p className="mt-1 whitespace-pre-wrap text-error">{result.data.error ?? 'The router gave no reason.'}</p>
    ) : (
      <pre className="mt-2 max-h-52 overflow-auto rounded-inset bg-elevated/60 p-3 text-xs">{result.data.output}</pre>
    )
  if (failed && result.isError) return <p className="mt-1 text-text-secondary">The router gave no reason.</p>
  return (
    <Button size="sm" variant="ghost" disabled={result.isFetching} onClick={() => result.refetch()}>
      {result.isError ? 'Try again' : failed ? 'See why' : 'View output'}
    </Button>
  )
}

export function RunReport({
  tenant,
  id,
  readonly = false,
}: {
  tenant: string
  id: string
  readonly?: boolean
}) {
  const url = bulkUrl(tenant) + '/' + id
  const [typed, setTyped] = useState('')
  const query = useQuery({
    queryKey: ['bulk-run', url],
    queryFn: () => api.get<Run>(url).then((r) => r.data),
    gcTime: 0,
    retry: false,
    refetchInterval: (q) =>
      ['preview', 'reading', 'queued', 'running', 'pausing', 'stopping'].includes(
        q.state.data?.state ?? '',
      )
        ? 2500
        : false,
  })
  const action = useMutation({
    mutationFn: (name: string) =>
      api.post(url + '/' + name, null, { params: { count: Number(typed) } }),
    onSettled: () => {
      setTyped('')
      void query.refetch()
    },
  })
  if (query.isError)
    return (
      <p role="alert">
        Run unavailable. Only its creator can view it.{' '}
        <Button onClick={() => query.refetch()}>Retry</Button>
      </p>
    )
  const run = query.data
  if (!run) return <p role="status">Loading run…</p>
  const pending = run.steps.filter((s) => s.state === 'pending').length
  const ready = ['ready', 'paused'].includes(run.state)
  const active = ['queued', 'running'].includes(run.state)
  const counts = new Map<string, number>()
  for (const step of run.steps) counts.set(step.state, (counts.get(step.state) ?? 0) + 1)
  const busy = action.isPending || query.isFetching
  return (
    <section className="space-y-4 rounded-lg border border-border bg-panel p-6 text-sm">
      <h2 className="text-lg font-semibold">{RUN[run.state] ?? run.state}</h2>
      <code className="block break-all rounded-inset bg-elevated/60 p-3">{run.plan.command || run.plan.path}</code>
      <p role="status">
        {counted(run.steps.length, 'device', 'devices')}: {Array.from(counts, ([s, n]) => n + ' ' + (STEP[s] ?? s)).join(', ')}
      </p>
      <GatewayImpact impact={run.impact} ids={run.steps.map((s) => s.id)} />
      {run.plan.command ? (
        <p className="text-text-secondary">
          Done means the router accepted the command. TOD doesn’t check what it changed.
        </p>
      ) : (
        <pre className="whitespace-pre-wrap break-all">
          Requested fields {JSON.stringify(run.plan.properties, null, 2)}
        </pre>
      )}
      <div className="max-h-96 divide-y divide-border-subtle overflow-auto border-y border-border-subtle">
        {run.steps.map((s) => (
          <div key={s.id} className="break-words py-2.5">
            <strong className="font-medium">{s.name}</strong>{' '}
            <span className="text-text-secondary">{STEP[s.state] ?? s.state}</span>
            {s.evidence && (
              <div className="font-mono text-xs">
                {typeof s.evidence.before === 'number' ? (
                  <p>
                    Exact matches {s.evidence.before} →{' '}
                    {String(s.evidence.observed ?? s.evidence.after ?? (s.evidence.before || 1))}{' '}
                    {s.evidence.after === undefined && s.evidence.observed === undefined
                      ? '(planned)'
                      : '(observed)'}
                  </p>
                ) : (
                  Object.entries(run.plan.properties ?? {}).map(([key, value]) => {
                    const actual = (s.evidence?.observed ?? s.evidence?.after) as
                      | Record<string, string>
                      | undefined
                    return (
                      <p key={key}>
                        {key} · {(s.evidence?.before as Record<string, string>)[key] ?? 'unknown'} →{' '}
                        {actual ? (actual[key] ?? 'unknown') : value}{' '}
                        {actual ? '(observed)' : '(planned)'}
                      </p>
                    )
                  })
                )}
              </div>
            )}
            {(s.state === 'success' || (s.state === 'unknown' && run.plan.command)) && (
              <Output url={url + '/output/' + s.id} failed={s.state !== 'success'} />
            )}
          </div>
        ))}
      </div>
      {counts.has('unknown') && (
        <p role="alert">Unknown outcome. Inspect the device before attempting the change again.</p>
      )}
      {run.state === 'paused' && (
        <p role="alert">
          Check uncertain results on the device. Resume skips attempted devices and runs pending
          targets only.
        </p>
      )}
      {action.isError && (
        <p role="alert">
          {getErrorMessage(action.error, 'That did not go through. Check the state above before trying again.')}
        </p>
      )}
      {!readonly && (
        <div className="flex flex-wrap items-end gap-2">
          {ready && pending > 0 && (
            <>
              <p className="w-full">
                This can cut off your access to a router, and it doesn’t undo itself. For a risky
                change, push a template instead: it rolls back if the router stops answering.
              </p>
              <label>
                Type {pending} to confirm
                <Input value={typed} onChange={(e) => setTyped(e.target.value)} />
              </label>
              <Button
                disabled={busy || typed !== String(pending)}
                onClick={() => action.mutate(run.state === 'ready' ? 'start' : 'resume')}
              >
                {run.state === 'ready' ? 'Run' : 'Resume'} on {pending}
              </Button>
            </>
          )}
          {active && (
            <Button disabled={busy} onClick={() => action.mutate('pause')}>
              Pause
            </Button>
          )}
          {(ready || active || ['preview', 'reading'].includes(run.state)) && (
            <Button
              disabled={busy}
              variant="outline"
              onClick={async () => {
                if (await confirmAction('Stop remaining devices? In-flight work may finish.'))
                  action.mutate('cancel')
              }}
            >
              Stop
            </Button>
          )}
        </div>
      )}
    </section>
  )
}

/** The button that turns a plan into a run to review. Nothing reaches a router here. */
export function PrepareRun({ tenant, plan, ids, disabled = false, onReady }: {
  tenant: string
  plan: Plan
  ids: string[]
  disabled?: boolean
  onReady: (id: string) => void
}) {
  const client = useQueryClient()
  const create = useMutation({
    mutationFn: () => api.post<{ id: string }>(bulkUrl(tenant), { ...plan, ids }),
    onSuccess: (r) => {
      onReady(r.data.id)
      void client.invalidateQueries({ queryKey: ['bulk-history', tenant] })
    },
  })
  const over = ids.length > MOST
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <Button disabled={disabled || create.isPending || !ids.length || over} onClick={() => create.mutate()}>
        Review on {counted(ids.length, 'device', 'devices')}
      </Button>
      {over && <p>One run takes up to {MOST} devices.</p>}
      {create.isError && (
        <p role="alert" className="text-error">
          {getErrorMessage(create.error, 'The run could not be prepared. Check recent runs before trying again.')}
        </p>
      )}
    </div>
  )
}

export function RecentRuns({ tenant, kind, onOpen }: {
  tenant: string
  kind: 'command' | 'config'
  onOpen: (id: string) => void
}) {
  const [all, setAll] = useState(false)
  const history = useQuery({
    queryKey: ['bulk-history', tenant, kind],
    queryFn: () =>
      api
        .get<{ id: string; state: string; created_at: string }[]>(bulkUrl(tenant), { params: { kind } })
        .then((r) => r.data),
    refetchInterval: 15000,
  })
  if (history.isError) return <p role="alert" className="mt-6 text-sm">Your recent runs did not load.</p>
  if (!history.data?.length) return null
  return (
    <section className="mt-8 text-sm" aria-labelledby="recent-runs">
      <h2 id="recent-runs" className="mb-2 font-semibold">Your recent runs</h2>
      <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
        {history.data.slice(0, all ? undefined : 5).map((r) => (
          <li key={r.id}>
            <button type="button" className="flex w-full items-center gap-4 px-6 py-3 text-left hover:bg-elevated/60" onClick={() => onOpen(r.id)}>
              <span className="flex-1 font-medium">{formatDateTime(r.created_at)}</span>{' '}
              <span className="text-text-secondary">{RUN[r.state] ?? r.state}</span>
            </button>
          </li>
        ))}
      </ul>
      {!all && history.data.length > 5 && (
        <Button variant="ghost" size="sm" className="mt-2" onClick={() => setAll(true)}>Show all {history.data.length}</Button>
      )}
    </section>
  )
}

export function BulkRuns({ tenant, kind, plan, ids = [] }: {
  tenant: string
  kind: 'command' | 'config'
  plan?: Plan
  ids?: string[]
}) {
  const [id, setId] = useState('')
  if (id)
    return (
      <div className="space-y-3">
        <Button variant="secondary" size="sm" onClick={() => setId('')}>Back to recent runs</Button>
        <RunReport key={id} tenant={tenant} id={id} />
      </div>
    )
  return (
    <div>
      {plan && <PrepareRun tenant={tenant} plan={plan} ids={ids} onReady={setId} />}
      <RecentRuns tenant={tenant} kind={kind} onOpen={setId} />
    </div>
  )
}
