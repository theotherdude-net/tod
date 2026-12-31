import { selectedPlatform } from '@/lib/devicePlatform'
import { NativeSelect } from '@/components/ui/native-select'
import { sitesApi } from '@/lib/api'
import { useQuery } from '@tanstack/react-query'
import { useNavigate, useSearch } from '@tanstack/react-router'
import { Search, X } from 'lucide-react'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Button } from '@/components/ui/button'
import { useCallback, useRef, useEffect } from 'react'

interface DeviceFiltersProps {
  tenantId: string
}

const DEBOUNCE_MS = 300

export function DeviceFilters({ tenantId }: DeviceFiltersProps) {
  // Use relative navigation for filter params
  const navigate = useNavigate()
  // Safely get search params
  let searchObj: {
    platform?: string
    site?: string
    issues?: boolean
    search?: string
    status?: string
    device_type?: string
    page?: number
    page_size?: number
  } = {}
  try {
    // eslint-disable-next-line react-hooks/rules-of-hooks
    searchObj = useSearch({
      from: '/_authenticated/tenants/$tenantId/devices/',
    }) as typeof searchObj
  } catch {
    searchObj = {}
  }

  const { data } = useQuery({
    queryKey: ['sites', tenantId],
    queryFn: () => sitesApi.list(tenantId),
  })
  const searchText = searchObj.search ?? ''
  const statusFilter = searchObj.status ?? ''
  const deviceTypeFilter = selectedPlatform(searchObj) ?? ''

  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  // Sync input value with URL param
  useEffect(() => {
    if (inputRef.current && inputRef.current.value !== searchText) {
      inputRef.current.value = searchText
    }
  }, [searchText])

  const updateFilter = useCallback(
    (updates: Record<string, string | number | boolean | undefined>) => {
      void navigate({
        to: '/tenants/$tenantId/devices',
        params: { tenantId },
        search: (prev) => ({ ...prev, ...updates, page: 1 }),
      })
    },
    [navigate, tenantId],
  )

  const handleSearch = (value: string) => {
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => {
      updateFilter({ search: value || undefined })
    }, DEBOUNCE_MS)
  }

  const handleStatus = (value: string) => {
    updateFilter({ status: value === 'all' ? undefined : value })
  }

  const handleDeviceType = (value: string) => {
    updateFilter({
      device_type: undefined,
      platform: value === 'all' ? undefined : value,
    })
  }

  const hasFilters = !!(
    searchText ||
    statusFilter ||
    deviceTypeFilter ||
    searchObj.site ||
    searchObj.issues
  )

  const clearFilters = () => {
    if (inputRef.current) inputRef.current.value = ''
    updateFilter({
      search: undefined,
      status: undefined,
      device_type: undefined,
      platform: undefined,
      site: undefined,
      issues: undefined,
    })
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      {/* Text search */}
      <div className="relative flex-1 max-w-xs">
        <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-text-muted" />
        <Input
          ref={inputRef}
          className="pl-8"
          placeholder="Find a device, IP or site"
          aria-label="Search devices"
          defaultValue={searchText}
          onChange={(e) => handleSearch(e.target.value)}
        />
      </div>

      {/* Status filter */}
      <Select value={statusFilter || 'all'} onValueChange={handleStatus}>
        <SelectTrigger className="w-32">
          <SelectValue placeholder="All status" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">All status</SelectItem>
          <SelectItem value="online">Online</SelectItem>
          <SelectItem value="degraded">Degraded</SelectItem>
          <SelectItem value="offline">Offline</SelectItem>
          <SelectItem value="unknown">Not Yet Polled</SelectItem>
        </SelectContent>
      </Select>

      {/* Device type filter */}
      <Select
        value={deviceTypeFilter || 'all'}
        onValueChange={handleDeviceType}
      >
        <SelectTrigger className="w-32">
          <SelectValue placeholder="All platforms" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">All platforms</SelectItem>
          <SelectItem value="MikroTik">MikroTik</SelectItem>
          <SelectItem value="Proxmox VE">Proxmox VE</SelectItem>
          <SelectItem value="UniFi">UniFi</SelectItem>
          <SelectItem value="SNMP">SNMP</SelectItem>
        </SelectContent>
      </Select>

      {!!data?.sites.length && (
        <NativeSelect
          aria-label="Site"
          value={searchObj.site ?? ''}
          onChange={(e) => updateFilter({ site: e.target.value || undefined })}
        >
          <option value="">All sites</option>
          {data.sites.map((s) => (
            <option key={s.id}>{s.name}</option>
          ))}
        </NativeSelect>
      )}
      <label>
        <input
          type="checkbox"
          checked={!!searchObj.issues}
          onChange={(e) =>
            updateFilter({ issues: e.target.checked || undefined })
          }
        />{' '}
        Needs review
      </label>
      {hasFilters && (
        <Button
          variant="ghost"
          size="sm"
          onClick={clearFilters}
          className="text-text-muted"
        >
          <X className="h-3.5 w-3.5 mr-1" />
          Clear
        </Button>
      )}
    </div>
  )
}
