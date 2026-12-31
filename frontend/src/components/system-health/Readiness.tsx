import { useMutation, useQuery } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { saveDownload } from '@/lib/saveDownload'
import { formatDateTime } from '@/lib/utils'
import { APP_VERSION } from '@/lib/version'

interface Report {
  checks: { name: string; detail: string; ok: boolean; latency_ms?: number }[]
  passed: boolean
  email_enabled: boolean
  checked_at: string
  notices?: string[]
}

export function Readiness() {
  const query = useQuery({
    queryKey: ['system-checks'],
    queryFn: ({ signal }) =>
      api.get<Report>('/api/system-health/checks', { timeout: 16000, signal }).then((r) => r.data),
    refetchInterval: 60000,
    retry: false,
    gcTime: 0,
  })
  const bundle = useMutation({
    mutationFn: () => saveDownload(
      api.get<Blob>('/api/system-health/diagnostics', { responseType: 'blob', timeout: 16000 }), 'tod-diagnostics.zip', 'application/zip',
    ),
  })
  const data = query.data
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold">Upgrade readiness</h2>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" disabled={query.isFetching} onClick={() => void query.refetch()}>
            {query.isFetching ? 'Checking…' : 'Run checks'}
          </Button>
          <Button size="sm" variant="secondary" disabled={bundle.isPending} onClick={() => bundle.mutate()}>
            {bundle.isPending ? 'Preparing…' : 'Diagnostic bundle'}
          </Button>
        </div>
      </div>
      {bundle.isError && <p role="alert" className="text-error">{getErrorMessage(bundle.error, 'The bundle did not download.')}</p>}
      {query.isError && (
        <p role="alert">{getErrorMessage(query.error, 'The checks could not run.')}{data && ' Showing the last results.'}</p>
      )}
      {data ? (
        <>
          <p className="text-text-secondary">
            {data.passed ? 'Automated checks passed' : 'Review the flagged checks before upgrading'}. Checked {formatDateTime(data.checked_at)}.
            System email is {data.email_enabled ? 'on' : 'off'}.
          </p>
          {data.notices?.map((notice) => <p key={notice} role="note" className="text-warning">{notice}</p>)}
          <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
            {/* What needs a look comes first. */}
            {[...data.checks].sort((a, b) => Number(a.ok) - Number(b.ok)).map((c) => (
              <li key={c.name} className="flex flex-wrap items-center gap-x-6 gap-y-1 px-6 py-3">
                <div className="min-w-0 flex-1 basis-64 [overflow-wrap:anywhere]">
                  <h3 className="font-medium">{c.name}</h3>
                  <p className="text-text-secondary">{c.detail}{c.latency_ms != null && `, ${c.latency_ms} ms`}</p>
                </div>
                <span className={c.ok ? 'text-success' : 'text-warning'}>{c.ok ? 'Pass' : 'Review'}</span>
              </li>
            ))}
          </ul>
        </>
      ) : !query.isError && <p role="status" className="text-text-secondary">Checking…</p>}
      <section className="space-y-2 pt-2 text-text-secondary">
        <h3 className="font-medium text-text-primary">Before you change versions</h3>
        <p>
          These checks compare the database with TOD {APP_VERSION}. Check what the new release needs, and the free space on the Docker and
          database hosts, yourself.
        </p>
        <p>
          Take and test a backup of the whole installation: the database, the Git store and the OpenBao recovery material. Router backups
          alone cannot restore TOD.
        </p>
        <p>The diagnostic bundle holds the version, the time and check results only. Look through it before you share it.</p>
      </section>
    </div>
  )
}
