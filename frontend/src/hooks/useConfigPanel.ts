/**
 * Reusable hooks for config panel browse/apply operations.
 *
 * useConfigBrowse — wraps configEditorApi.browse with TanStack Query caching
 * useConfigPanel  — manages pending changes and sending them
 */

import { useState, useCallback } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useBlocker } from '@tanstack/react-router'
import { confirmAction } from '@/components/ui/confirm-action'
import { toast } from 'sonner'
import { configEditorApi } from '@/lib/configEditorApi'
import type { ConfigChange } from '@/lib/configPanelTypes'

// ---------------------------------------------------------------------------
// useConfigBrowse
// ---------------------------------------------------------------------------

interface UseConfigBrowseOptions {
  /** Only fetch when true (tab active guard) */
  enabled?: boolean
  /** Refetch interval in ms (0 = disabled) */
  refetchInterval?: number
}

/**
 * Wraps configEditorApi.browse with TanStack Query for automatic caching,
 * refetching, and loading/error state management.
 */
export function useConfigBrowse(
  tenantId: string,
  deviceId: string,
  path: string,
  options: UseConfigBrowseOptions = {},
) {
  const { enabled = true, refetchInterval = 0 } = options

  const query = useQuery({
    queryKey: ['config-browse', tenantId, deviceId, path],
    queryFn: () => configEditorApi.browse(tenantId, deviceId, path),
    enabled: enabled && !!tenantId && !!deviceId && !!path,
    refetchInterval: refetchInterval || undefined,
    staleTime: 30_000, // 30s — config doesn't change often
  })

  return {
    entries: query.data?.entries ?? [],
    isLoading: query.isLoading,
    error: query.error,
    refetch: query.refetch,
  }
}

// ---------------------------------------------------------------------------
// useConfigPanel
// ---------------------------------------------------------------------------

/**
 * Collects changes and sends them through the config editor API.
 */
export function useConfigPanel(
  tenantId: string,
  deviceId: string,
) {
  const queryClient = useQueryClient()
  const [pendingChanges, setPendingChanges] = useState<ConfigChange[]>([])

  useBlocker({
    disabled: pendingChanges.length === 0,
    enableBeforeUnload: pendingChanges.length > 0,
    shouldBlockFn: async () => !(await confirmAction('Discard pending configuration changes?', undefined, 'Discard')),
  })

  const addChange = useCallback((change: ConfigChange) => {
    setPendingChanges((prev) => [...prev, change])
  }, [])

  const removeChange = useCallback((index: number) => {
    setPendingChanges((prev) => prev.filter((_, i) => i !== index))
  }, [])

  const clearChanges = useCallback(() => {
    setPendingChanges([])
  }, [])

  const applyMutation = useMutation({
    mutationFn: async (changes: ConfigChange[]) => {
      // One command after another over the binary API. Nothing reverts them: the review before
      // sending is the safety. Restores and template pushes run in RouterOS Safe Mode over SSH
      // (backend/app/services/safe_mode.py); do not promise that here until this does too.
      for (const change of changes) {
        let result
        switch (change.operation) {
          case 'add':
            result = await configEditorApi.addEntry(
              tenantId,
              deviceId,
              change.path,
              change.properties,
            )
            break
          case 'set':
            result = await configEditorApi.setEntry(
              tenantId,
              deviceId,
              change.path,
              change.entryId,
              change.properties,
            )
            break
          case 'remove':
            if (!change.entryId) {
              throw new Error(`Remove operation requires entryId: ${change.description}`)
            }
            result = await configEditorApi.removeEntry(
              tenantId,
              deviceId,
              change.path,
              change.entryId,
            )
            break
        }
        if (!result.success) {
          throw new Error(result.error ?? `Failed: ${change.description}`)
        }
        // Remove only this confirmed operation, preserving later edits and failed work.
        setPendingChanges(queue => {
          const index = queue.indexOf(change)
          return index < 0 ? queue : queue.filter((_, i) => i !== index)
        })
      }
    },
    onSuccess: (_, changes) => {
      const count = changes.length
      toast.success(`${count} change${count !== 1 ? 's' : ''} applied successfully`)
    },
    onSettled: () => {
      // Invalidate all config-browse queries for this device to refresh data
      queryClient.invalidateQueries({
        queryKey: ['config-browse', tenantId, deviceId],
      })
    },
    onError: (error: Error) => {
      toast.error('Configuration failed', {
        description: error.message,
      })
    },
  })

  const applyChanges = useCallback(() => {
    if (applyMutation.isPending || pendingChanges.length === 0) return
    applyMutation.mutate(pendingChanges)
  }, [pendingChanges, applyMutation])

  return {
    pendingChanges,
    addChange,
    removeChange,
    clearChanges,
    applyChanges,
    isApplying: applyMutation.isPending,
  }
}
