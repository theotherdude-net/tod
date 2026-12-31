import { NativeSelect } from '@/components/ui/native-select'
import { useUIStore } from '@/lib/store'
import { MoreActions } from '@/components/ui/more-actions'
import { canDelete, canWrite, useAuth } from '@/lib/auth'
import { DeviceStatus } from '@/components/ui/device-status'
import { confirmAction } from '@/components/ui/confirm-action'
import { useRef, useState, useCallback } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useVirtualRows } from '@/hooks/useVirtualRows'
import { ChevronUp, ChevronDown, ChevronsUpDown, Monitor, MapPin } from 'lucide-react'
import { useFleetSelection } from '@/hooks/useFleetSelection'
import { MaintenanceForm } from '@/components/maintenance/MaintenanceForm'
import { toast } from '@/components/ui/toast'
import { devicesApi, deviceTagsApi, sitesApi, type DeviceResponse } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { useShortcut } from '@/hooks/useShortcut'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { formatUptime, formatDateTime, relativeTime, shortModel } from '@/lib/utils'
import { cn } from '@/lib/utils'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { DeviceLink } from '@/components/ui/device-link'
import { TableSkeleton } from '@/components/ui/page-skeleton'
import { EmptyState } from '@/components/ui/empty-state'

interface FleetTableProps {
  tenantId: string
  search?: string
  status?: string
  deviceType?: string
  platform?: string
  site?: string
  issues?: boolean
  sortBy?: string
  sortDir?: 'asc' | 'desc'
  page?: number
  pageSize?: number
}

type SortDir = 'asc' | 'desc'

const deviceTypes = new Map([
  ['routeros', 'RouterOS'],
  ['proxmox', 'Proxmox'],
  ['snmp', 'SNMP'],
])

function DeviceType({ device }: { device: DeviceResponse }) {
  const type = device.unifi_linked ? 'UniFi' : deviceTypes.get(device.device_type) ?? 'Other'
  return <span className="text-xs text-text-secondary">{type}</span>
}

interface SortHeaderProps {
  column: string
  label: string
  currentSort: string
  currentDir: SortDir
  onSort: (col: string) => void
  className?: string
}

function SortHeader({ column, label, currentSort, currentDir, onSort, className }: SortHeaderProps) {
  const isActive = currentSort === column
  const ariaSortValue: 'ascending' | 'descending' | 'none' = isActive
    ? (currentDir === 'asc' ? 'ascending' : 'descending')
    : 'none'

  return (
    <th scope="col" className={cn('px-2 py-2 text-xs font-semibold text-text-muted', className)} aria-sort={ariaSortValue}>
      <button
        className="flex items-center gap-1 hover:text-text-primary transition-colors group"
        onClick={() => onSort(column)}
        data-testid={`sort-${column}`}
      >
        {label}
        {isActive ? (
          currentDir === 'asc' ? (
            <ChevronUp className="h-3 w-3 text-text-secondary" />
          ) : (
            <ChevronDown className="h-3 w-3 text-text-secondary" />
          )
        ) : (
          <ChevronsUpDown className="h-3 w-3 text-text-muted group-hover:text-text-secondary" />
        )}
      </button>
    </th>
  )
}

function DeviceCard({ device, tenantId }: { device: DeviceResponse; tenantId: string }) {
  return (
    <div
      className="w-full text-left rounded-lg border border-border bg-panel p-3 hover:bg-elevated/30 transition-[background-color] duration-[50ms] min-h-[44px]"
      data-testid={`device-card-${device.hostname}`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <DeviceStatus maintenance={device.in_maintenance} status={device.status} />
          <DeviceType device={device} />
          <DeviceLink tenantId={tenantId} deviceId={device.id} className="font-medium text-sm text-text-primary truncate">{device.hostname}</DeviceLink>
        </div>
        <span className="text-xs text-text-muted shrink-0">{formatUptime(device.uptime_seconds)}</span>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-3 text-xs text-text-secondary">
        <span className="font-mono">{device.ip_address || '—'}</span>
        {device.model && <span>{shortModel(device.model)}</span>}
        {(device.routeros_version || device.firmware_version) && <span>v{device.routeros_version || device.firmware_version}</span>}
      </div>
      <p className="mt-1 text-xs text-text-muted">{device.site_name ?? 'Unassigned'} · Last seen <span className="whitespace-nowrap" title={formatDateTime(device.last_seen)}>{relativeTime(device.last_seen)}</span></p>
      {device.tags.length > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-1">
          {device.tags.map((tag) => (
            <Badge key={tag.id} color={tag.color} className="text-[10px]">{tag.name}</Badge>
          ))}
        </div>
      )}
    </div>
  )
}

const VIRTUAL_SCROLL_THRESHOLD = 100
const EMPTY_DEVICES: DeviceResponse[] = []
const VIRTUAL_ROW_HEIGHT = 48
const VIRTUAL_OVERSCAN = 10

export function FleetTable({
  tenantId,
  search,
  status,
  deviceType, platform, site, issues,
  sortBy = 'hostname',
  sortDir = 'asc',
  page = 1,
  pageSize = 25,
}: FleetTableProps) {
  const {user} = useAuth()
  const freshness = useUIStore(s => s.freshness)
  const review = issues ? freshness : undefined
  const navigate = useNavigate()
  function openRow(event: React.MouseEvent, deviceId: string) {
    if ((event.target as Element).closest('a, button, input, label') || window.getSelection()?.toString()) return
    void navigate({to:'/tenants/$tenantId/devices/$deviceId',params:{tenantId,deviceId}})
  }
  const queryClient = useQueryClient()
  const scrollContainerRef = useRef<HTMLDivElement>(null)
  const { ids: selectedIds, select: setSelectedIds, toggle: toggleSelection } = useFleetSelection(tenantId)
  const [maintenance, setMaintenance] = useState(false)
  const tags = useQuery({
    queryKey: ['device-tags', tenantId],
    queryFn: () => deviceTagsApi.list(tenantId),
    enabled: canWrite(user) && selectedIds.size > 0,
  })
  const tag = useMutation({
    mutationFn: ({ ids, tagId }: { ids: string[], tagId: string }) => devicesApi.bulkTag(tenantId, ids, tagId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['devices', tenantId] })
      toast({ title: 'Tag applied' })
    },
    onError: () => toast({ title: 'Tag not applied. Check the selection and retry.', variant: 'destructive' }),
  })
  const [bulkAssignOpen, setBulkAssignOpen] = useState(false)
  const [bulkSiteId, setBulkSiteId] = useState<string>('')

  const { data: sitesData } = useQuery({
    queryKey: ['sites', tenantId],
    queryFn: () => sitesApi.list(tenantId),
  })

  const bulkAssignMutation = useMutation({
    mutationFn: ({ siteId, deviceIds }: { siteId: string; deviceIds: string[] }) =>
      sitesApi.bulkAssign(tenantId, siteId, deviceIds),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['devices'] })
      void queryClient.invalidateQueries({ queryKey: ['sites'] })
      setSelectedIds(new Set())
      setBulkAssignOpen(false)
      setBulkSiteId('')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (deviceId: string) => devicesApi.delete(tenantId, deviceId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['devices'] })
    },
  })

  async function handleDeleteDevice(deviceId: string, hostname: string) {
    if (await confirmAction(`Delete ${hostname}? This cannot be undone.`, hostname, 'Delete device')) {
      deleteMutation.mutate(deviceId)
    }
  }

  const { data, isLoading, isFetching, isError, refetch } = useQuery({
    refetchInterval: 30000,
    queryKey: ['devices', tenantId, { search, status, deviceType, platform, site, review, sortBy, sortDir, page, pageSize }],
    queryFn: () =>
      devicesApi.list(tenantId, {
        search,
        status,
        device_type: deviceType, platform, site_name: site, review_minutes: review,
        sort_by: sortBy,
        sort_dir: sortDir,
        page,
        page_size: pageSize,
      }),
    placeholderData: (prev) => prev,
  })

  const updateSearch = (updates: Record<string, string | number | undefined>) => {
    void navigate({
      to: '/tenants/$tenantId/devices',
      params: { tenantId },
      search: (prev) => ({ ...prev, ...updates }),
    })
  }

  const handleSort = (col: string) => {
    const newDir: SortDir =
      col === sortBy ? (sortDir === 'asc' ? 'desc' : 'asc') : 'asc'
    updateSearch({ sort_by: col, sort_dir: newDir, page: 1 })
  }

  const handleDeviceClick = useCallback((device: DeviceResponse) => {
    void navigate({
      to: '/tenants/$tenantId/devices/$deviceId',
      params: { tenantId, deviceId: device.id },
    })
  }, [navigate, tenantId])

  const totalPages = data ? Math.ceil(data.total / data.page_size) : 0
  const startItem = data ? (data.page - 1) * data.page_size + 1 : 0
  const endItem = data ? Math.min(data.page * data.page_size, data.total) : 0

  const sortProps = { currentSort: sortBy, currentDir: sortDir as SortDir, onSort: handleSort }

  const items = data?.items ?? EMPTY_DEVICES
  const useVirtual = items.length > VIRTUAL_SCROLL_THRESHOLD
  const [selectedIndex, setSelectedIndex] = useState(-1)

  // j/k/Enter keyboard navigation for device list
  const hasItems = items.length > 0
  useShortcut(
    'j',
    useCallback(() => {
      setSelectedIndex((prev) => Math.min(prev + 1, items.length - 1))
    }, [items.length]),
    hasItems,
  )
  useShortcut(
    'k',
    useCallback(() => {
      setSelectedIndex((prev) => Math.max(prev - 1, 0))
    }, []),
    hasItems,
  )
  useShortcut(
    'Enter',
    useCallback(() => {
      if (selectedIndex >= 0 && selectedIndex < items.length) {
        handleDeviceClick(items[selectedIndex])
      }
    }, [selectedIndex, items, handleDeviceClick]),
    hasItems && selectedIndex >= 0,
  )

  const virtualizer = useVirtualRows({
    count: items.length,
    getScrollElement: () => scrollContainerRef.current,
    estimateSize: () => VIRTUAL_ROW_HEIGHT,
    overscan: VIRTUAL_OVERSCAN,
    enabled: useVirtual,
  })

  const pageSelected = items.length > 0 && items.every(d => selectedIds.has(d.id))
  const toggleSelectAll = () => {
    const next = new Set(selectedIds)
    for (const d of items) {
      if (pageSelected) next.delete(d.id)
      else next.add(d.id)
    }
    setSelectedIds(next)
  }

  if (isError && !data) return <p role="alert">Device list unavailable. <button className="underline" onClick={() => refetch()}>Retry</button></p>

  function renderDeviceRow(device: DeviceResponse) {
    return (
      <>
        <td className="px-2 py-1.5 text-center w-8">
          <input
            type="checkbox"
            aria-label={'Select ' + device.hostname} disabled={!canWrite(user)}
            checked={selectedIds.has(device.id)}
            onChange={() => toggleSelection(device.id)}
            className="h-3.5 w-3.5 rounded border-border accent-accent"
            onClick={(e) => e.stopPropagation()}
          />
        </td>
        <td className="px-2 py-1.5 text-center">
          <DeviceStatus maintenance={device.in_maintenance} status={device.status} />
        </td>
        <td className="px-2 py-1.5 text-center w-8">
          <DeviceType device={device} />
        </td>
        <td className="px-2 py-1.5 font-medium text-text-primary"><DeviceLink tenantId={tenantId} deviceId={device.id}>{device.hostname}</DeviceLink></td>
        <td className="px-2 py-1.5 font-mono text-xs text-text-secondary">
          {device.ip_address || '—'}
        </td>
        <td className="px-2 py-1.5 text-text-muted">{shortModel(device.model) ?? '—'}</td>
        <td className="px-2 py-1.5 text-text-secondary">
          {device.site_id ? (
            <Link
              to="/tenants/$tenantId/sites/$siteId"
              params={{ tenantId, siteId: device.site_id }}
              className="text-text-secondary hover:text-text-primary transition-colors text-xs truncate max-w-[120px] inline-block"
            >
              {device.site_name}
            </Link>
          ) : (
            <span className="text-text-muted text-xs">—</span>
          )}
        </td>
        <td className="px-2 py-1.5 text-text-secondary">
          {device.routeros_version || device.firmware_version || '—'}
          {device.routeros_version && device.firmware_version && (
            <div className="text-xs text-text-muted">Firmware {device.firmware_version}</div>
          )}
        </td>
        <td className="px-2 py-1.5 text-right text-text-secondary">
          {formatUptime(device.uptime_seconds)}
        </td>
        <td className="px-2 py-1.5 text-xs text-text-muted">
          <span className="whitespace-nowrap" title={formatDateTime(device.last_seen)}>{relativeTime(device.last_seen)}</span>
        </td>
        <td className="px-2 py-1.5">
          <div className="flex flex-wrap gap-1">
            {device.tags.map((tag) => (
              <Badge key={tag.id} color={tag.color} className="text-xs">
                {tag.name}
              </Badge>
            ))}
          </div>
        </td>
        <td className="px-2 py-1.5 w-8">
          {canDelete(user) && <MoreActions label={device.hostname} action="Delete device"
            onSelect={() => void handleDeleteDevice(device.id, device.hostname)} />}
        </td>
      </>
    )
  }

  const tableHead = (
    <thead>
      <tr className="border-b border-border">
        <th scope="col" className="px-2 py-2 w-8">
          <input
            type="checkbox"
            aria-label="Select page" disabled={!canWrite(user)}
            checked={pageSelected}
            onChange={toggleSelectAll}
            className="h-3.5 w-3.5 rounded border-border accent-accent"
          />
        </th>
        <th scope="col" className="px-2 py-2 text-xs font-semibold text-text-muted w-6"><span className="text-xs">Status</span></th>
        <th scope="col" className="px-2 py-2 text-xs font-semibold text-text-muted w-8"><span className="text-xs">Type</span></th>
        <SortHeader column="hostname" label="Hostname" {...sortProps} className="text-left" />
        <SortHeader column="ip_address" label="IP" {...sortProps} className="text-left" />
        <SortHeader column="model" label="Model" {...sortProps} className="text-left" />
        <th scope="col" className="px-2 py-2 text-xs font-semibold text-text-muted text-left">Site</th>
        <SortHeader column="version" label="Version" {...sortProps} className="text-left" />
        <SortHeader column="uptime_seconds" label="Uptime" {...sortProps} className="text-right" />
        <SortHeader column="last_seen" label="Last Seen" {...sortProps} className="text-left" />
        <th scope="col" className="px-2 py-2 text-xs font-semibold text-text-muted text-left">Tags</th>
        <th scope="col" className="px-2 py-2 w-8"><span className="sr-only">Actions</span></th>
      </tr>
    </thead>
  )

  return (
    <div className="space-y-2" data-testid="fleet-table">
      {/* Mobile card view (below lg:) */}
      <div className={cn(
        'lg:hidden space-y-2',
        isFetching && !isLoading && 'opacity-70',
      )}>
        {isLoading ? (
          <TableSkeleton />
        ) : items.length === 0 ? (
          <EmptyState
            icon={Monitor}
            title={search || status || deviceType ? 'No matching devices' : 'No devices yet'}
            description={search || status || deviceType ? 'Try changing your filters.' : 'Add your first device to start monitoring your network.'}
            action={{
              label: 'Add Device',
              onClick: () => void navigate({
                to: '/tenants/$tenantId/devices',
                params: { tenantId },
                search: { add: 'true' },
              }),
            }}
          />
        ) : (
          items.map((device) => (
            <DeviceCard
              key={device.id}
              device={device}
              tenantId={tenantId}
            />
          ))
        )}
      </div>

      {/* Desktop table view (lg: and above) */}
      <div
        className={cn(
          'hidden lg:block rounded-lg border border-border overflow-hidden transition-opacity',
          isFetching && !isLoading && 'opacity-70',
        )}
      >
        {useVirtual ? (
          /* Virtual scrolling for large lists (>100 items) */
          <div className="overflow-x-auto">
            <div className="min-w-[900px]">
              <table className="w-full text-sm">
                {tableHead}
              </table>
              <div
                ref={scrollContainerRef}
                className="max-h-[calc(100vh-300px)] overflow-y-auto"
              >
                <div
                  style={{ height: `${virtualizer.height}px`, position: 'relative' }}
                >
                  <table className="w-full text-sm">
                    <tbody>
                      {virtualizer.rows.map((virtualRow) => {
                        const device = items[virtualRow.index]
                        return (
                          <tr
                            key={device.id}
                            onClick={e => openRow(e, device.id)}
                            data-index={virtualRow.index}
                            ref={virtualizer.measureElement}
                            className={cn(
                              'border-b border-border/50 hover:bg-elevated/30 transition-[background-color] duration-[50ms] group/row',
                              selectedIndex === virtualRow.index && 'bg-elevated/50',
                            )}
                            style={{
                              position: 'absolute',
                              top: 0,
                              left: 0,
                              width: '100%',
                              height: `${virtualRow.size}px`,
                              transform: `translateY(${virtualRow.start}px)`,
                            }}
                          >
                            {renderDeviceRow(device)}
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>
        ) : (
          /* Standard table for small lists (<=100 items) */
          <div className="overflow-x-auto">
            <table className="w-full text-sm min-w-[900px]">
              {tableHead}
              <tbody>
                {isLoading ? (
                  <tr>
                    <td colSpan={11} className="px-3 py-4">
                      <TableSkeleton />
                    </td>
                  </tr>
                ) : items.length === 0 ? (
                  <tr>
                    <td colSpan={11}>
                      <EmptyState
                        icon={Monitor}
                        title={search || status || deviceType ? 'No matching devices' : 'No devices yet'}
                        description={search || status || deviceType ? 'Try changing your filters.' : 'Add your first device to start monitoring your network.'}
                        action={{
                          label: 'Add Device',
                          onClick: () => void navigate({
                            to: '/tenants/$tenantId/devices',
                            params: { tenantId },
                            search: { add: 'true' },
                          }),
                        }}
                      />
                    </td>
                  </tr>
                ) : (
                  items.map((device, idx) => (
                    <tr
                      key={device.id}
                      onClick={e => openRow(e, device.id)}
                      data-testid={`device-row-${device.hostname}`}
                      className={cn(
                        'border-b border-border/50 hover:bg-elevated/30 transition-[background-color] duration-[50ms] group/row',
                        selectedIndex === idx && 'bg-elevated/50',
                      )}
                    >
                      {renderDeviceRow(device)}
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Bulk assign action bar */}
      {canWrite(user) && selectedIds.size > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-elevated p-3">
          <span className="text-sm text-text-secondary">{selectedIds.size} device{selectedIds.size !== 1 ? 's' : ''} selected</span>
          <Button size="sm" variant="outline" onClick={() => setBulkAssignOpen(true)}>
            <MapPin className="h-3.5 w-3.5 mr-1" /> Assign to site
          </Button>
          <Button size="sm" variant="outline" onClick={() => setMaintenance(true)}>Maintenance</Button>
          <Link to="/bulk-commands">RouterOS bulk commands</Link>
          {tags.data?.length ? (
            <NativeSelect aria-label="Add tag to selection" className="rounded border bg-panel p-2" disabled={tag.isPending || selectedIds.size > 1000} value=""
              onChange={async e => {
                const target = tags.data.find(t => t.id === e.target.value)
                if (target && await confirmAction(`Add “${target.name}” to ${selectedIds.size} selected devices across all pages?`)) tag.mutate({ ids: [...selectedIds], tagId: target.id })
              }}>
              <option value="">{selectedIds.size > 1000 ? 'Select up to 1,000 to tag' : 'Add tag…'}</option>
              {tags.data.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
            </NativeSelect>
          ) : null}
          <Button size="sm" variant="ghost" onClick={() => setSelectedIds(new Set())}>
            Clear
          </Button>
        </div>
      )}

      {maintenance && <MaintenanceForm open tenantId={tenantId} initialIds={selectedIds} onOpenChange={setMaintenance} />}
      {/* Bulk assign dialog */}
      <Dialog open={bulkAssignOpen} onOpenChange={setBulkAssignOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Assign {selectedIds.size} device{selectedIds.size !== 1 ? 's' : ''} to site</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 mt-2">
            <Select value={bulkSiteId} onValueChange={setBulkSiteId}>
              <SelectTrigger className="h-9 text-sm">
                <SelectValue placeholder="Select a site..." />
              </SelectTrigger>
              <SelectContent>
                {sitesData?.sites.map((s) => (
                  <SelectItem key={s.id} value={s.id}>{s.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setBulkAssignOpen(false)}>Cancel</Button>
              <Button
                disabled={!bulkSiteId || bulkAssignMutation.isPending}
                onClick={() => bulkAssignMutation.mutate({ siteId: bulkSiteId, deviceIds: Array.from(selectedIds) })}
              >
                {bulkAssignMutation.isPending ? 'Assigning...' : 'Assign'}
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* Pagination (shown for both views) */}
      {data && data.total > 0 && (
        <div className="flex items-center justify-between text-xs text-text-muted">
          <span>
            Showing {startItem}–{endItem} of {data.total} device{data.total !== 1 ? 's' : ''}
          </span>
          <div className="flex items-center gap-3">
            <Select
              value={String(pageSize)}
              onValueChange={(v) => updateSearch({ page_size: parseInt(v), page: 1 })}
            >
              <SelectTrigger className="h-8 w-28 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="25">25 / page</SelectItem>
                <SelectItem value="50">50 / page</SelectItem>
                <SelectItem value="100">100 / page</SelectItem>
                <SelectItem value="250">250 / page</SelectItem>
              </SelectContent>
            </Select>

            <div className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => updateSearch({ page: page - 1 })}
                disabled={page <= 1}
                className="h-7 px-2"
                data-testid="pagination-prev"
              >
                Prev
              </Button>
              <span className="px-2">
                {page} / {totalPages}
              </span>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => updateSearch({ page: page + 1 })}
                disabled={page >= totalPages}
                className="h-7 px-2"
                data-testid="pagination-next"
              >
                Next
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
