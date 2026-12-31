import { PageHeader } from '@/components/ui/page-header'
/**
 * ConfigEditorPage -- main config editor page with tree sidebar navigation,
 * entry table, add/edit/delete forms, and command executor.
 *
 * This page requires a device to be selected. If accessed via the sidebar
 * without a device, it shows a device picker. Once a device is selected,
 * users can browse RouterOS menu paths and manage entries.
 */

import { useLocation } from '@tanstack/react-router'
import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { configEditorApi } from '@/lib/configEditorApi'
import { metricsApi, type InventoryDevice } from '@/lib/api'
import { useAuth, isSuperAdmin, canWrite } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { getErrorMessage } from '@/lib/errors'
import { Button } from '@/components/ui/button'
import { DeviceStatus } from '@/components/ui/device-status'
import { Input } from '@/components/ui/input'
import { toast } from '@/components/ui/toast'
import { ProviderConfig } from './ProviderConfig'
import { MenuTree } from './MenuTree'
import { EntryTable } from './EntryTable'
import { EntryForm } from './EntryForm'
import { CommandExecutor } from './CommandExecutor'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

declare module '@tanstack/react-router' {
  interface HistoryState {
    configTarget?: { tenantId: string; deviceId: string }
  }
}

/** What tells one entry from another when it is about to be deleted. */
const DELETE_DETAILS = {
  '.id': 'ID', name: 'Name', chain: 'Chain', action: 'Action', protocol: 'Protocol',
  'src-address': 'Source', 'dst-port': 'Port', address: 'Address', comment: 'Comment',
}
const SHOWN = 50

function DeviceChoice({ devices, loading, choose }: {
  devices?: InventoryDevice[]
  loading: boolean
  choose: (id: string) => void
}) {
  const [term, setTerm] = useState('')
  const online = devices?.filter((d) => d.status === 'online' && (d.device_type !== 'snmp' || d.unifi_linked)) ?? []
  if (loading) return <p role="status" className="mt-2 text-text-secondary">Loading devices…</p>
  if (!online.length) {
    return (
      <p className="mt-2 text-text-secondary">
        {devices?.length ? 'No device that TOD can configure is online.' : 'No devices found for this organization.'}
      </p>
    )
  }
  const find = term.trim().toLowerCase()
  const found = online.filter((d) => `${d.hostname} ${d.ip_address} ${d.model ?? ''}`.toLowerCase().includes(find))
  return (
    <>
      <p className="mt-2 text-text-secondary">Choose an online device to see available settings.</p>
      <Input type="search" aria-label="Find a device" placeholder="Name, address or model" className="mt-5 max-w-md"
        value={term} onChange={(e) => setTerm(e.target.value)} />
      <ul className="mt-4 divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel" data-testid="select-device">
        {found.slice(0, SHOWN).map((d) => (
          <li key={d.id}>
            <button type="button" className="flex w-full items-center gap-4 px-6 py-3 text-left hover:bg-elevated/60" onClick={() => choose(d.id)}>
              <span className="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]">{d.hostname}</span>{' '}
              <span className="text-text-secondary">{d.model}</span>{' '}
              <span className="w-32 text-right text-text-secondary">{d.ip_address}</span>
            </button>
          </li>
        ))}
      </ul>
      {!found.length && <p className="mt-4">No online device matches.</p>}
      {found.length > SHOWN && (
        <p className="mt-3 text-sm text-text-muted">Showing {SHOWN} of {found.length}. Type part of a name to find the others.</p>
      )}
    </>
  )
}

export function ConfigEditorPage() {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const isSuper = isSuperAdmin(user)
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuper ? (selectedTenantId ?? '') : (user?.tenant_id ?? '')

  const target = useLocation({ select: location => location.state.configTarget })
  const [selectedDeviceId, setSelectedDeviceId] = useState<string | null>(
    target?.tenantId === tenantId ? target.deviceId : null,
  )
  const [currentPath, setCurrentPath] = useState('/interface')

  // Form state
  const [formOpen, setFormOpen] = useState(false)
  const [formMode, setFormMode] = useState<'add' | 'edit'>('add')
  const [editingEntry, setEditingEntry] = useState<Record<string, string> | undefined>()
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false)
  const [deletingEntry, setDeletingEntry] = useState<Record<string, string> | null>(null)

  // Fetch fleet devices for device selection
  const { data: devices, isLoading: devicesLoading } = useQuery({
    queryKey: ['fleet-devices', tenantId],
    queryFn: () => metricsApi.inventory(tenantId),
    enabled: !!tenantId,
  })

  // Get selected device info
  const selectedDevice = devices?.find((d) => d.id === selectedDeviceId)
  const isOnline = selectedDevice?.status === 'online'

  // Browse entries at current path
  const {
    data: browseData,
    isLoading: browsing,
    error: browseError,
    refetch,
  } = useQuery({
    queryKey: ['config-editor', selectedDeviceId, currentPath],
    queryFn: () => configEditorApi.browse(tenantId, selectedDeviceId!, currentPath),
    enabled: !!selectedDeviceId && isOnline && selectedDevice?.device_type === 'routeros',
    retry: false,
  })

  const entries = browseData?.entries ?? []
  const columns = entries.length > 0 ? Object.keys(entries[0]).filter((k) => k !== '.id') : []

  // Mutations
  const addMutation = useMutation({
    mutationFn: (props: Record<string, string>) =>
      configEditorApi.addEntry(tenantId, selectedDeviceId!, currentPath, props),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['config-editor', selectedDeviceId, currentPath] })
      toast({ title: 'Entry added successfully' })
    },
    onError: (err) => toast({ title: 'Failed to add entry', description: getErrorMessage(err), variant: 'destructive' }),
  })

  const setMutation = useMutation({
    mutationFn: ({ entryId, props }: { entryId: string; props: Record<string, string> }) =>
      configEditorApi.setEntry(tenantId, selectedDeviceId!, currentPath, entryId, props),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['config-editor', selectedDeviceId, currentPath] })
      toast({ title: 'Entry updated successfully' })
    },
    onError: (err) => toast({ title: 'Failed to update entry', description: getErrorMessage(err), variant: 'destructive' }),
  })

  const removeMutation = useMutation({
    mutationFn: (entryId: string) =>
      configEditorApi.removeEntry(tenantId, selectedDeviceId!, currentPath, entryId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['config-editor', selectedDeviceId, currentPath] })
      toast({ title: 'Entry removed' })
      setDeleteConfirmOpen(false)
      setDeletingEntry(null)
    },
    onError: (err) => toast({ title: 'Failed to remove entry', description: getErrorMessage(err), variant: 'destructive' }),
  })

  const handleAdd = () => {
    setFormMode('add')
    setEditingEntry(undefined)
    setFormOpen(true)
  }

  const handleEdit = (entry: Record<string, string>) => {
    setFormMode('edit')
    setEditingEntry(entry)
    setFormOpen(true)
  }

  const handleDelete = (entry: Record<string, string>) => {
    setDeletingEntry(entry)
    setDeleteConfirmOpen(true)
  }

  const handleFormSubmit = async (properties: Record<string, string>) => {
    if (formMode === 'add') {
      await addMutation.mutateAsync(properties)
    } else if (editingEntry) {
      const entryId = editingEntry['.id']
      if (!entryId) throw new Error('Entry has no .id field')
      await setMutation.mutateAsync({ entryId, props: properties })
    }
  }

  const handleConfirmDelete = () => {
    if (deletingEntry?.['.id']) {
      removeMutation.mutate(deletingEntry['.id'])
    }
  }

  // Super_admin with no tenant selected -- prompt to use header organization selector
  if (isSuper && !tenantId) {
    return (
      <>
        <PageHeader>Configuration</PageHeader>
        <p className="mt-2 text-text-secondary">Select an organization in the header to view its devices.</p>
      </>
    )
  }

  if (!selectedDevice) {
    return (
      <>
        <PageHeader>Configuration</PageHeader>
        <DeviceChoice devices={devices} loading={devicesLoading} choose={setSelectedDeviceId} />
      </>
    )
  }

  if (selectedDevice.device_type !== 'routeros') {
    return <ProviderConfig key={tenantId+selectedDevice.id} device={selectedDevice} tenant={tenantId} back={() => setSelectedDeviceId(null)} />
  }

  return (
    <div data-testid="config-editor">
      <div className="device-head mb-6">
        <div>
          <PageHeader>Configuration</PageHeader>
          <div className="device-facts">
            <span>{selectedDevice.hostname}</span>
            <DeviceStatus status={selectedDevice.status} />
            <span>{selectedDevice.ip_address}</span>
          </div>
        </div>
        <Button variant="secondary" onClick={() => setSelectedDeviceId(null)}>Change device</Button>
      </div>

      {!isOnline && (
        <p role="status" className="mb-4 text-warning">
          This device is currently offline. Configuration needs a live connection.
        </p>
      )}

      <div className="overflow-hidden rounded-lg border border-border bg-panel">
        <div className="md:flex">
        <MenuTree onPathSelect={setCurrentPath} currentPath={currentPath} />
        <div className="min-w-0 flex-1 p-6">
          <EntryTable
            key={selectedDevice.id + currentPath}
            entries={entries}
            currentPath={currentPath}
            isLoading={browsing}
            error={browseError ? getErrorMessage(browseError, 'The router did not answer.') : null}
            onRetry={() => void refetch()}
            onEdit={handleEdit}
            onDelete={handleDelete}
            onAdd={handleAdd}
          />
        </div>
      </div>

      {canWrite(user) && <CommandExecutor
        hostname={selectedDevice.hostname}
        tenantId={tenantId}
        deviceId={selectedDevice.id}
        currentPath={currentPath}
      />}
      </div>

      {/* Entry Form Dialog */}
      {formOpen && <EntryForm
        key={selectedDevice.id + currentPath}
        target={selectedDevice.hostname + ' · ' + currentPath}
        open={formOpen}
        onClose={() => setFormOpen(false)}
        mode={formMode}
        entry={editingEntry}
        columns={columns}
        onSubmit={handleFormSubmit}
      />}

      {/* Delete Confirmation Dialog */}
      <Dialog open={deleteConfirmOpen} onOpenChange={(o) => !o && setDeleteConfirmOpen(false)}>
        <DialogContent className="max-w-sm bg-panel border-border text-text-primary">
          <DialogHeader>
            <DialogTitle>Delete this entry?</DialogTitle>
          </DialogHeader>
          <DialogDescription>
            Remove this entry from {selectedDevice.hostname} · {currentPath}? This applies immediately without automatic rollback.
          </DialogDescription>

          {/* Entry details */}
          {deletingEntry && (
            <dl className="space-y-1 rounded-inset bg-elevated/60 p-3 text-sm">
              {Object.entries(DELETE_DETAILS).filter(([key]) => deletingEntry[key]).map(([key, name]) => (
                <div key={key} className="flex gap-3">
                  <dt className="w-20 shrink-0 text-text-muted">{name}</dt>
                  <dd className="min-w-0 [overflow-wrap:anywhere]">{deletingEntry[key]}</dd>
                </div>
              ))}
            </dl>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <Button
              variant="outline"
              size="sm"
              className="text-xs"
              onClick={() => setDeleteConfirmOpen(false)}
            >
              Cancel
            </Button>
            <Button
              size="sm"
              variant="destructive"
              className="text-xs"
              onClick={handleConfirmDelete}
              disabled={removeMutation.isPending}
            >
              {removeMutation.isPending && <Loader2 className="h-3 w-3 animate-spin mr-1" />}
              Delete
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
