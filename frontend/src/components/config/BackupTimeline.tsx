import { formatDateTime, relativeTime } from '@/lib/utils'
import { Download, Lock, RotateCcw } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import type { BackupFile, ConfigBackupEntry } from '@/lib/api'
import { cn } from '@/lib/utils'

interface BackupTimelineProps {
  backups: ConfigBackupEntry[]
  selectedShas: string[]
  downloading: boolean
  onDownload: (sha: string, file: BackupFile) => void
  onSelectSha: (sha: string) => void
  /** Absent for a caller who may not restore. */
  onRestore?: (sha: string) => void
  onCompare: (sha1: string, sha2: string) => void
}

function triggerBadgeClass(type: ConfigBackupEntry['trigger_type']) {
  switch (type) {
    case 'scheduled':
      return 'border-info/50 bg-info/10 text-info'
    case 'manual':
      return 'border-success/50 bg-success/10 text-success'
    case 'pre-restore':
    case 'pre-template-push':
    case 'pre-rollback':
      return 'border-warning/50 bg-warning/10 text-warning'
    case 'checkpoint':
      return 'border-accent/50 bg-accent/10 text-accent'
    case 'config-change':
      return 'border-chart-2/50 bg-chart-2/10 text-chart-2'
    default:
      return 'border-muted bg-muted/10 text-text-muted'
  }
}

function triggerLabel(type: ConfigBackupEntry['trigger_type']) {
  switch (type) {
    case 'scheduled':
      return 'Scheduled'
    case 'manual':
      return 'Manual'
    case 'pre-restore':
      return 'Pre-restore'
    case 'pre-template-push':
      return 'Pre-push'
    case 'pre-rollback':
      return 'Pre-rollback'
    case 'checkpoint':
      return 'Checkpoint'
    case 'config-change':
      return 'Config Change'
    default:
      return type
  }
}

function LineDelta({
  added,
  removed,
  isFirst,
}: {
  added: number | null
  removed: number | null
  isFirst: boolean
}) {
  if (isFirst) {
    return <span className="text-xs text-text-muted italic">Initial backup</span>
  }
  return (
    <span className="text-xs font-mono">
      {added !== null && (
        <span className="text-success">+{added}</span>
      )}
      {added !== null && removed !== null && (
        <span className="text-text-muted mx-0.5">/</span>
      )}
      {removed !== null && (
        <span className="text-error">-{removed}</span>
      )}
    </span>
  )
}

export function BackupTimeline({
  backups,
  selectedShas,
  onSelectSha,
  onDownload,
  downloading,
  onRestore,
  onCompare,
}: BackupTimelineProps) {
  const canCompare = selectedShas.length === 2

  if (backups.length === 0) {
    return null
  }

  return (
    <div className="space-y-2">
      {canCompare && (
        <div className="flex justify-end">
          <button
            onClick={() => onCompare(selectedShas[0], selectedShas[1])}
            className="text-xs px-3 py-1 rounded border border-info/50 bg-info/10 text-info hover:bg-info/20 transition-colors"
          >
            Compare selected
          </button>
        </div>
      )}

      {/* Vertical timeline */}
      <div className="relative">
        {/* Connecting line */}
        <div className="absolute left-3 top-4 bottom-4 w-px bg-elevated" />

        <div className="space-y-1">
          {backups.map((backup, idx) => {
            const isSelected = selectedShas.includes(backup.commit_sha)
            const isFirst = idx === backups.length - 1

            const files = backup.available_files ?? []
            const hasExport = files.includes('export.rsc')
            const revision = backup.commit_sha.slice(0, 7)
            return (
              <div
                key={backup.id}
                className={cn(
                  'relative rounded-lg border py-2 pl-8 pr-2',
                  isSelected ? 'border-info bg-info/10' : 'border-transparent',
                  hasExport && 'hover:bg-elevated/50',
                )}
              >
                {/* Timeline dot */}
                <div
                  className={cn(
                    'absolute left-2 top-3.5 h-2 w-2 rounded-full border',
                    isSelected
                      ? 'border-info bg-accent'
                      : 'border-border bg-elevated',
                  )}
                />

                {/* Content */}
                <button
                  type="button"
                  className="block w-full space-y-1 text-left"
                  disabled={!hasExport || (canCompare && !isSelected)}
                  aria-pressed={isSelected}
                  aria-label={`Select ${revision} for comparison`}
                  onClick={() => onSelectSha(backup.commit_sha)}
                >
                  <span className="flex items-center gap-2 flex-wrap">
                    <Badge className={cn('text-xs', triggerBadgeClass(backup.trigger_type))}>
                      {triggerLabel(backup.trigger_type)}
                    </Badge>
                    {backup.encryption_tier != null && (
                      <span
                        className="inline-flex items-center gap-0.5 text-xs text-info"
                        title={`Encrypted (Tier ${backup.encryption_tier})`}
                      >
                        <Lock className="h-3 w-3" />
                      </span>
                    )}
                    <LineDelta
                      added={backup.lines_added}
                      removed={backup.lines_removed}
                      isFirst={isFirst}
                    />
                  </span>
                  <span className="flex items-center gap-2">
                    <span
                      className="text-xs text-text-muted"
                      title={formatDateTime(backup.created_at)}
                    >
                      {relativeTime(backup.created_at)}
                    </span>
                    <span className="text-xs text-text-muted font-mono">
                      {revision}
                    </span>
                  </span>
                </button>
                {!files.length ? (
                  <p className="mt-1 text-xs text-text-muted">Files are not in backup storage.</p>
                ) : (
                  <div className="mt-1 flex flex-wrap items-center gap-3 text-xs">
                    {(['export.rsc', 'backup.bin'] as const).map((file) => {
                      const label = file === 'export.rsc' ? 'Export' : 'Binary'
                      return files.includes(file) ? (
                        <button
                          key={file}
                          type="button"
                          className="inline-flex items-center gap-1 py-1 text-info hover:underline"
                          aria-label={`Download ${file} for ${revision}`}
                          disabled={downloading}
                          onClick={() => onDownload(backup.commit_sha, file)}
                        >
                          <Download className="h-3.5 w-3.5" /> {label}
                        </button>
                      ) : (
                        <span key={file} className="text-text-muted">
                          {file === 'export.rsc'
                            ? 'Export is not in backup storage: this backup cannot be compared or restored.'
                            : 'Binary is not in backup storage.'}
                        </span>
                      )
                    })}
                    {hasExport && onRestore && (
                      <button
                        type="button"
                        onClick={() => onRestore(backup.commit_sha)}
                        className="ml-auto inline-flex items-center gap-1 py-1 text-info hover:underline"
                        aria-label={`Restore ${revision}`}
                      >
                        <RotateCcw className="h-3.5 w-3.5" /> Restore
                      </button>
                    )}
                  </div>
                )}
                <details className="mt-1 text-xs text-text-muted">
                  <summary className="cursor-pointer">Details</summary>
                  <p className="break-all font-mono">Revision {backup.commit_sha}</p>
                  <p>
                    {backup.encryption_tier != null
                      ? `Encrypted (Tier ${backup.encryption_tier})`
                      : 'Not encrypted'}
                  </p>
                </details>
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}
