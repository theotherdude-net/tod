import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { firmwareApi, type FirmwareUpgradeJob } from '@/lib/firmwareApi'
import { formatDateTime, groupsOf } from '@/lib/utils'
import type { Shown } from './UpgradeProgressModal'
import { rolloutWord, upgradeColor, upgradeWord } from './upgradeWords'

const FIRST = 5
const nameOf = (job: FirmwareUpgradeJob) => job.device_hostname || job.device_id.slice(0, 8)

export function UpgradeHistory({ tenantId, onOpen }: { tenantId: string; onOpen: (shown: Shown) => void }) {
  const [page, setPage] = useState(1)
  const [all, setAll] = useState(false)
  const jobs = useQuery({
    queryKey: ['upgrade-jobs', tenantId, page],
    queryFn: () => firmwareApi.getUpgradeJobs(tenantId, { page }),
    refetchInterval: 15000,
  })
  if (jobs.isError) return <p role="alert" className="mt-8 text-sm">Recent upgrades did not load.</p>
  if (!jobs.data?.total) return null

  // Upgrades started together read as one line.
  const rows = groupsOf(jobs.data.items, j => j.rollout_group_id ?? j.id)
  const more = page * jobs.data.per_page < jobs.data.total
  return (
    <section className="mt-8 text-sm" aria-labelledby="recent-upgrades">
      <h2 id="recent-upgrades" className="mb-2 font-semibold">Recent upgrades</h2>
      <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
        {rows.slice(0, all ? undefined : FIRST).map(own => {
          const [job] = own
          const word = rolloutWord(own)
          return (
            <li key={job.id}>
              <button type="button" className="flex w-full flex-wrap items-center gap-x-4 px-6 py-3 text-left hover:bg-elevated/60"
                onClick={() => onOpen(job.rollout_group_id ? { group: job.rollout_group_id } : { job: job.id })}>
                <span className="min-w-0 flex-1 basis-48 font-medium [overflow-wrap:anywhere]">
                  {own.slice(0, 3).map(nameOf).join(', ')}{own.length > 3 && ' and others'}
                </span>{' '}
                <span className="text-text-secondary">{job.target_version}</span>{' '}
                <span className={upgradeColor(word)}>{upgradeWord(word)}</span>{' '}
                <span className="text-text-muted">{formatDateTime(job.scheduled_at ?? job.created_at)}</span>
              </button>
            </li>
          )
        })}
      </ul>
      {!all && (rows.length > FIRST || more) && <Button variant="ghost" size="sm" className="mt-2" onClick={() => setAll(true)}>Show more</Button>}
      {all && (page > 1 || more) && (
        <div className="mt-2 flex gap-2">
          <Button variant="ghost" size="sm" disabled={page === 1} onClick={() => setPage(page - 1)}>Newer</Button>
          <Button variant="ghost" size="sm" disabled={!more} onClick={() => setPage(page + 1)}>Older</Button>
        </div>
      )}
    </section>
  )
}
