import { formatDateTime, relativeTime } from '@/lib/utils'
import { lazy, Suspense, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, Plus, RefreshCw } from 'lucide-react'
import { configApi, type BackupFile } from '@/lib/api'
import { canWrite, useAuth } from '@/lib/auth'
import { toast } from '@/components/ui/toast'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ErrorBoundary } from '@/components/ui/error-boundary'
import { BackupTimeline } from './BackupTimeline'
import { RestoreButton } from './RestoreButton'

// Load the diff engine, syntax highlighter and CSS only for a comparison.
const ConfigDiffViewer = lazy(async () => ({
  default: (await import('./ConfigDiffViewer')).ConfigDiffViewer,
}))

interface ConfigTabProps {
  tenantId: string
  deviceId: string
  deviceHostname: string
  active?: boolean
}

export function ConfigTab({
  tenantId,
  deviceId,
  deviceHostname,
  active = true,
}: ConfigTabProps) {
  const queryClient = useQueryClient()
  const writes = canWrite(useAuth().user)
  const [selectedShas, setSelectedShas] = useState<string[]>([])
  const [diffShas, setDiffShas] = useState<[string, string] | null>(null)

  // Restore dialog state
  const [restoreSha, setRestoreSha] = useState<string | null>(null)
  const [restoreOpen, setRestoreOpen] = useState(false)

  const { data: backups, isLoading, isError } = useQuery({
    queryKey: ['config-backups', tenantId, deviceId, 'files'],
    queryFn: () => configApi.listBackups(tenantId, deviceId, true),
    enabled: active,
  })

  const download = useMutation({
    mutationFn: async ({ sha, file }: { sha: string; file: BackupFile }) => {
      const data = await configApi.downloadBackup(tenantId, deviceId, sha, file)
      const link = document.createElement('a')
      link.href = URL.createObjectURL(data)
      link.download = `${deviceHostname.replace(/[^a-zA-Z0-9._-]/g, '_')}-${sha.slice(0, 8)}-${file}`
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
    },
    onError: () => {
      toast({ title: 'Backup download failed', variant: 'destructive' })
      queryClient.invalidateQueries({ queryKey: ['config-backups', tenantId, deviceId] })
    },
  })

  const triggerMutation = useMutation({
    mutationFn: () => configApi.triggerBackup(tenantId, deviceId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ['config-backups', tenantId, deviceId],
      })
      toast({ title: 'Backup created', description: 'Config backup completed successfully.' })
    },
    onError: (err: unknown) => {
      const message = err instanceof Error ? err.message : 'Backup failed'
      toast({ title: 'Backup failed', description: message, variant: 'destructive' })
    },
  })

  const checkpointMutation = useMutation({
    mutationFn: () => configApi.createCheckpoint(tenantId, deviceId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ['config-backups', tenantId, deviceId],
      })
      toast({ title: 'Checkpoint created', description: 'Restore point saved successfully.' })
    },
    onError: (err: unknown) => {
      const message = err instanceof Error ? err.message : 'Failed to create checkpoint'
      toast({ title: 'Checkpoint failed', description: message, variant: 'destructive' })
    },
  })

  const canCompare = (sha: string) =>
    backups?.some((b) => b.commit_sha === sha && b.available_files?.includes('export.rsc'))
  const selected = selectedShas.filter(canCompare)

  const handleSelectSha = (sha: string) => {
    setSelectedShas(selected.includes(sha) ? selected.filter((s) => s !== sha) : [...selected, sha])
    // Clear diff view when selection changes
    setDiffShas(null)
  }

  const handleCompare = (sha1: string, sha2: string) => {
    setDiffShas([sha1, sha2])
  }

  const handleRestore = (sha: string) => {
    setRestoreSha(sha)
    setRestoreOpen(true)
  }

  const handleRestoreComplete = () => {
    void queryClient.invalidateQueries({
      queryKey: ['config-backups', tenantId, deviceId],
    })
    setSelectedShas([])
    setDiffShas(null)
  }

  const oldBackup = diffShas && backups?.find((b) => b.commit_sha === diffShas[0])
  const newBackup = diffShas && backups?.find((b) => b.commit_sha === diffShas[1])

  // A run is recorded only when its capture succeeded, so the newest run is the last success.
  const last = backups?.length
    ? backups.reduce((a, b) => (Date.parse(b.created_at) > Date.parse(a.created_at) ? b : a))
    : undefined

  // Find backup entry for restore dialog
  const restoreEntry = restoreSha
    ? backups?.find((b) => b.commit_sha === restoreSha)
    : null

  return (
    <div className="mt-4 space-y-4">
      {/* Header bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-medium text-text-secondary">Config Backups</h3>
          {backups && (
            <p className="text-sm">
              {last
                ? `Last successful backup ${formatDateTime(last.created_at)} · ${relativeTime(last.created_at)} · ${last.encryption_tier != null ? 'Encrypted' : 'Not encrypted'}`
                : 'Never backed up'}
            </p>
          )}
        </div>
        <div className="flex items-center gap-2">
          {selected.length > 0 && (
            <span className="text-xs text-text-muted">
              {selected.length} selected
            </span>
          )}
          {writes && (
            <div className="flex">
              <Button
                variant="outline"
                size="sm"
                className="rounded-r-none"
                onClick={() => triggerMutation.mutate()}
                disabled={triggerMutation.isPending}
              >
                {triggerMutation.isPending ? (
                  <>
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                    Backing up...
                  </>
                ) : (
                  <>
                    <Plus className="h-3.5 w-3.5" />
                    Back up now
                  </>
                )}
              </Button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    variant="outline"
                    size="sm"
                    className="rounded-l-none border-l-0 px-2"
                    aria-label="More backup actions"
                    disabled={checkpointMutation.isPending}
                  >
                    <ChevronDown className="h-3.5 w-3.5" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onSelect={() => checkpointMutation.mutate()}>
                    Save a checkpoint before changes
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          )}
        </div>
      </div>

      {/* Main layout: timeline left, diff right */}
      <div className="flex flex-col gap-4 lg:flex-row">
        {/* Timeline panel */}
        <div className="min-w-0 lg:w-80 lg:shrink-0">
          {isLoading ? (
            <div className="py-8 text-center">
              <span className="text-[9px] text-text-muted">Loading&hellip;</span>
            </div>
          ) : isError ? (
            <p role="alert">Unable to load backup history.</p>
          ) : !backups || backups.length === 0 ? (
            <div className="rounded-lg border border-border bg-panel p-6 text-center text-sm text-text-muted">
              {writes ? 'No backups yet. Use Back up now to make the first.' : 'No backups yet.'}
            </div>
          ) : (
            <BackupTimeline
              backups={backups}
              selectedShas={selected}
              onDownload={(sha, file) => download.mutate({ sha, file })}
              downloading={download.isPending}
              onSelectSha={handleSelectSha}
              onRestore={writes ? handleRestore : undefined}
              onCompare={handleCompare}
            />
          )}
        </div>

        {/* Diff panel */}
        <div className="flex-1 min-w-0">
          {diffShas && diffShas.every(canCompare) ? (
            <ErrorBoundary fallback={<p role="alert">Unable to load the comparison. Refresh the page to retry.</p>}>
              <Suspense fallback={<p role="status">Loading comparison…</p>}>
                <ConfigDiffViewer
                  tenantId={tenantId}
                  deviceId={deviceId}
                  oldSha={diffShas[0]}
                  newSha={diffShas[1]}
                  oldDate={oldBackup?.created_at ?? ''}
                  newDate={newBackup?.created_at ?? ''}
                  isEncrypted={oldBackup?.encryption_tier != null || newBackup?.encryption_tier != null}
                />
              </Suspense>
            </ErrorBoundary>
          ) : (
            <div className="rounded-lg border border-border bg-panel p-8 text-center text-sm text-text-muted h-full flex items-center justify-center min-h-32">
              {selected.length < 2
                ? 'Select two backups from the timeline to compare'
                : 'Click "Compare selected" to view the diff'}
            </div>
          )}
        </div>
      </div>

      {/* Restore dialog */}
      {restoreSha && canCompare(restoreSha) && (
        <RestoreButton
          tenantId={tenantId}
          deviceId={deviceId}
          commitSha={restoreSha}
          backupDate={
            restoreEntry
              ? formatDateTime(restoreEntry.created_at)
              : restoreSha.slice(0, 7)
          }
          deviceHostname={deviceHostname}
          open={restoreOpen}
          onOpenChange={setRestoreOpen}
          onComplete={handleRestoreComplete}
        />
      )}
    </div>
  )
}
