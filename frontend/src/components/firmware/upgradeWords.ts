import type { FirmwareUpgradeJob } from '@/lib/firmwareApi'

const WORDS: Record<string, string> = {
  pending: 'Waiting', scheduled: 'Scheduled', downloading: 'Getting ready', uploading: 'Sending to the router', rebooting: 'Restarting',
  verifying: 'Checking the version', completed: 'Done', failed: 'Failed', paused: 'Paused',
}
export const ACTIVE = ['downloading', 'uploading', 'rebooting', 'verifying']

type Told = Pick<FirmwareUpgradeJob, 'status' | 'error_message'>

/** The server stores a cancelled upgrade as a failed one with this note. */
export const cancelled = (job: Told) =>
  job.status === 'failed' && /^(Cancelled|Aborted) by operator$/.test(job.error_message ?? '')

export const upgradeWord = (job: Told) => (cancelled(job) ? 'Cancelled' : WORDS[job.status] ?? job.status)

export const upgradeColor = (job: Told) =>
  job.status === 'failed' && !cancelled(job) ? 'text-error' : job.status === 'paused' ? 'text-warning'
    : job.status === 'completed' ? 'text-success' : 'text-text-secondary'

/** One word for several upgrades: whatever most needs a person comes first. */
export function rolloutWord(jobs: Told[]): Told {
  for (const status of ['paused', ...ACTIVE, 'failed', 'pending', 'scheduled', 'completed'] as const) {
    const found = jobs.find(j => j.status === status && !cancelled(j))
    if (found) return found
  }
  return jobs[0]
}
