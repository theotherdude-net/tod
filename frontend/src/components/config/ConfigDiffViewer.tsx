import { formatDateTime } from '@/lib/utils'
import { useUIStore } from '@/lib/store'
import { useState, useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { DiffView, DiffModeEnum, DiffFile } from '@git-diff-view/react'
import { createPatch } from 'diff'
import { highlighter } from '@git-diff-view/lowlight'
import '@git-diff-view/react/styles/diff-view.css'
import { Lock } from 'lucide-react'
import { configApi } from '@/lib/api'

interface ConfigDiffViewerProps {
  tenantId: string
  deviceId: string
  oldSha: string
  newSha: string
  oldDate: string
  newDate: string
  /** Whether either backup being compared is encrypted */
  isEncrypted?: boolean
}

function formatDate(iso: string) {
  return formatDateTime(iso)
}

// Compare the authorized exports in the browser. The server decrypts Tier 2.
export function ConfigDiffViewer({
  tenantId,
  deviceId,
  oldSha,
  newSha,
  oldDate,
  newDate,
  isEncrypted = false,
}: ConfigDiffViewerProps) {
  const theme = useUIStore((s) => s.theme)
  const [mode, setMode] = useState<DiffModeEnum>(DiffModeEnum.Split)

  const { data: oldText, isLoading: loadingOld } = useQuery({
    queryKey: ['config-export', tenantId, deviceId, oldSha],
    queryFn: () => configApi.getExportText(tenantId, deviceId, oldSha),
  })

  const { data: newText, isLoading: loadingNew } = useQuery({
    queryKey: ['config-export', tenantId, deviceId, newSha],
    queryFn: () => configApi.getExportText(tenantId, deviceId, newSha),
  })

  const diffFile = useMemo(() => {
    if (oldText === undefined || newText === undefined || oldText === newText) return null

    // DiffFile needs the unified patch including its headers. Bound the synchronous search.
    const patch = createPatch('export.rsc', oldText, newText, undefined, undefined, { timeout: 200 })
    if (patch === undefined) return null

    const file = DiffFile.createInstance({
      oldFile: {
        fileName: 'export.rsc',
        fileLang: 'routeros',
        content: oldText,
      },
      newFile: {
        fileName: 'export.rsc',
        fileLang: 'routeros',
        content: newText,
      },
      hunks: [patch],
    })

    file.initTheme(theme)
    file.init()
    file.buildSplitDiffLines()
    file.buildUnifiedDiffLines()

    return file
  }, [oldText, newText, theme])

  const isLoading = loadingOld || loadingNew

  return (
    <div className="rounded-lg border border-border bg-panel overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-border bg-panel">
        <div className="flex items-center gap-2 text-xs text-text-muted">
          {isEncrypted && (
            <span className="inline-flex items-center gap-1 text-info" title="Decrypted from encrypted backup">
              <Lock className="h-3 w-3" />
            </span>
          )}
          <span className="font-mono text-text-muted">{oldSha.slice(0, 7)}</span>
          {' '}
          <span className="text-text-muted">{formatDate(oldDate)}</span>
          {' '}
          <span className="text-text-muted mx-1">&rarr;</span>
          {' '}
          <span className="font-mono text-text-muted">{newSha.slice(0, 7)}</span>
          {' '}
          <span className="text-text-muted">{formatDate(newDate)}</span>
        </div>
        <div className="flex items-center gap-1">
          <button
            aria-pressed={mode === DiffModeEnum.Split}
            onClick={() => setMode(DiffModeEnum.Split)}
            className={`text-xs px-2 py-0.5 rounded transition-colors ${
              mode === DiffModeEnum.Split
                ? 'bg-border text-text-primary'
                : 'text-text-muted hover:text-text-primary/70'
            }`}
          >
            Split
          </button>
          <button
            aria-pressed={mode === DiffModeEnum.Unified}
            onClick={() => setMode(DiffModeEnum.Unified)}
            className={`text-xs px-2 py-0.5 rounded transition-colors ${
              mode === DiffModeEnum.Unified
                ? 'bg-border text-text-primary'
                : 'text-text-muted hover:text-text-primary/70'
            }`}
          >
            Unified
          </button>
        </div>
      </div>

      {/* Diff content */}
      {isLoading ? (
        <div className="py-8 text-center">
          <span className="text-[9px] text-text-muted">Loading&hellip;</span>
        </div>
      ) : !diffFile ? (
        <div role="status" className="p-8 text-center text-sm text-text-muted">
          {oldText === undefined || newText === undefined
            ? 'Unable to load backup contents.'
            : oldText === newText
              ? 'No configuration changes.'
              : 'Comparison took too long. Download both exports to compare them locally.'}
        </div>
      ) : (
        <div className="diff-view-wrapper overflow-auto max-h-[600px]">
          <DiffView
            diffFile={diffFile}
            diffViewMode={mode}
            diffViewTheme={theme}
            diffViewHighlight
            registerHighlighter={highlighter}
          />
        </div>
      )}
    </div>
  )
}
