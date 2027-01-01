import { SshKeySelect } from '@/components/fleet/SshKeySelect'
import { NativeSelect } from '@/components/ui/native-select'
import { confirmAction } from '@/components/ui/confirm-action'
import { ProxmoxHistory } from '@/components/fleet/ProxmoxResources'
import { CONFIGURE_SECTIONS, FORMER_ADDRESSES, monitorTabs, radioTabs } from '@/components/simple-config/deviceSections'
import { deviceCapabilitiesApi, offered, whyNot } from '@/lib/deviceCapabilitiesApi'
import { DeviceStatus } from '@/components/ui/device-status'
import { isAxiosError } from 'axios'
import { createFileRoute, Link, useNavigate } from '@tanstack/react-router'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  Ellipsis,
  Tag,
  FolderOpen,
  BellOff,
  BellRing,
  CheckCircle,
  ShieldCheck,
  ShieldAlert,
  ShieldOff,
  Shield,
} from 'lucide-react'
import { DevicePlace } from '@/components/sites/DevicePlace'
import { devicesApi, deviceGroupsApi, deviceTagsApi, configApi, type DeviceResponse, type DeviceUpdate, type PollingProfile } from '@/lib/api'
import { alertsApi } from '@/lib/alertsApi'
import { counted, shortModel } from '@/lib/utils'
import { useAuth, canWrite, canDelete } from '@/lib/auth'
import { toast } from '@/components/ui/toast'
import { Severity } from '@/components/ui/severity'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { formatUptime, formatDateTime, formatDate } from '@/lib/utils'
import { cn } from '@/lib/utils'
import { DetailPageSkeleton } from '@/components/ui/page-skeleton'
import { TableSkeleton } from '@/components/ui/page-skeleton'
import { DeviceBody } from '@/components/simple-config/DeviceBody'
import { Connect } from '@/components/fleet/Connect'
import { RollbackAlert } from '@/components/config/RollbackAlert'
import { DeviceIdentityPanel } from '@/components/fleet/DeviceIdentityPanel'
import { SNMPMetricsSection } from '@/components/fleet/SNMPMetricsSection'

// Before Configure was one entry, each configuration section and the simple setup had an address
// of its own (?view=firewall, ?view=setup). Those are accepted and sent on to Configure.
const OLD_ADDRESSES = [...FORMER_ADDRESSES, 'setup']
export const Route = createFileRoute(
  '/_authenticated/tenants/$tenantId/devices/$deviceId',
)({
  validateSearch: (search: Record<string, unknown>): { view?: string; section?: string } => {
    const { view, section } = search
    if (typeof view !== 'string' || ![...monitorTabs, ...radioTabs, 'configure', ...OLD_ADDRESSES].includes(view)) return {}
    return view === 'configure' && typeof section === 'string' && CONFIGURE_SECTIONS.includes(section) ? { view, section } : { view }
  },
  component: DeviceDetailPage,
})

// ---------------------------------------------------------------------------
// Edit Device Dialog
// ---------------------------------------------------------------------------

const profiles: Record<PollingProfile, string> = {
  inherit: 'Server default',
  'real-time': 'Real-time · 10 s',
  balanced: 'Balanced · 20 s',
  'low-bandwidth': 'Low bandwidth · 5 min',
  custom: 'Custom',
}

function pollingLabel(device: DeviceResponse, updatedAt: number) {
  const profile = device.polling_profile ?? 'inherit'
  const name = profile === 'custom' ? `Custom · ${device.polling_seconds} s` : profiles[profile]
  const boost = device.poll_boost_until
  if (boost && Date.parse(boost) > updatedAt) return `${name} · 5 s until ${formatDateTime(boost)}`
  if (device.poll_incident_until && Date.parse(device.poll_incident_until) > updatedAt) {
    return `${name} · incident checks until ${formatDateTime(device.poll_incident_until)}`
  }
  return name
}

function EditDeviceDialog({
  device,
  updatedAt,
  tenantId,
  open,
  onOpenChange,
}: {
  device: DeviceResponse
  updatedAt: number
  tenantId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const queryClient = useQueryClient()
  const [form, setForm] = useState<DeviceUpdate>({
    polling_profile: device.polling_profile ?? 'inherit',
    polling_seconds: device.polling_seconds ?? 60,
    hostname: device.hostname,
    ip_address: device.ip_address,
    api_port: device.api_port,
    api_ssl_port: device.api_ssl_port,
    ssh_port: device.ssh_port ?? 22,
    username: '',
    password: '',
    latitude: device.latitude ?? undefined,
    longitude: device.longitude ?? undefined,
  })

  const updateMutation = useMutation({
    mutationFn: (data: DeviceUpdate) => devicesApi.update(tenantId, device.id, data),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['device', tenantId, device.id] })
      void queryClient.invalidateQueries({ queryKey: ['devices', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['credential-profiles', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['credential-assignments', tenantId] })
      toast({ title: 'Device updated' })
      onOpenChange(false)
    },
    onError: () => toast({ title: 'Failed to update device', variant: 'destructive' }),
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    // Only send fields that are non-empty strings / defined numbers
    const payload: DeviceUpdate = {
      hostname: form.hostname || undefined,
      ip_address: form.ip_address || undefined,
      ...(device.device_type !== 'snmp' && {
      api_port: form.api_port,
      api_ssl_port: form.api_ssl_port,
      ssh_port: form.ssh_port,
      }),
      latitude: form.latitude,
      longitude: form.longitude,
    }
    if (form.polling_profile !== (device.polling_profile ?? 'inherit') ||
        (form.polling_profile === 'custom' && form.polling_seconds !== device.polling_seconds)) {
      payload.polling_profile = form.polling_profile
      if (form.polling_profile === 'custom') payload.polling_seconds = form.polling_seconds
    }
    if (form.poll_boost !== undefined) payload.poll_boost = form.poll_boost
    if (device.device_type === 'routeros' && form.ssh_credential_profile_id !== undefined &&
        form.ssh_credential_profile_id !== (device.ssh_credential_profile_id ?? null)) {
      payload.ssh_credential_profile_id = form.ssh_credential_profile_id
    }
    // Only include credentials if the user typed something
    if (form.username) payload.username = form.username
    if (form.password) payload.password = form.password
    updateMutation.mutate(payload)
  }

  const field = (
    id: string,
    label: string,
    value: string | number | undefined,
    onChange: (v: string) => void,
    opts?: { type?: string; placeholder?: string; min?: number; max?: number; required?: boolean },
  ) => (
    <div className="space-y-1">
      <Label htmlFor={id} className="text-xs text-text-secondary">
        {label}
      </Label>
      <Input
        id={id}
        type={opts?.type ?? 'text'}
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value)}
        placeholder={opts?.placeholder}
        min={opts?.min}
        max={opts?.max}
        required={opts?.required}
        className="h-8 text-sm"
      />
    </div>
  )

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="dialog-edit-device" className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Edit Device</DialogTitle>
          <DialogDescription className="sr-only">Update the address, polling settings and device login.</DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-4 mt-2">
          <div className="grid grid-cols-2 gap-3">
            {field('hostname', 'Hostname', form.hostname, (v) => setForm((f) => ({ ...f, hostname: v })))}
            {field('ip_address', 'IP Address', form.ip_address, (v) => setForm((f) => ({ ...f, ip_address: v })))}
            {device.device_type !== 'snmp' && <>
            {field('api_port', 'API Port', form.api_port, (v) => setForm((f) => ({ ...f, api_port: parseInt(v) || undefined })), { type: 'number' })}
            {field('api_ssl_port', 'API TLS Port', form.api_ssl_port, (v) => setForm((f) => ({ ...f, api_ssl_port: parseInt(v) || undefined })), { type: 'number' })}
            {field('ssh_port', 'SSH Port', form.ssh_port, (v) => setForm((f) => ({ ...f, ssh_port: v === '' ? undefined : Number(v) })), { type: 'number', min: 1, max: 65535, required: true })}
            </>}
          </div>

          <fieldset className="space-y-2 border-t border-border pt-3">
            <Label htmlFor="poll-profile">{device.device_type === 'snmp' ? 'SNMP polling' : 'Polling profile'}</Label>
            <NativeSelect id="poll-profile" className="block w-full rounded border border-border bg-panel p-2 text-sm"
              value={form.polling_profile} onChange={(e) => setForm({ ...form, polling_profile: e.target.value as PollingProfile })}>
              {Object.entries(profiles).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
            </NativeSelect>
            {form.polling_profile === 'custom' && field('poll-seconds', 'Seconds (10–300)', form.polling_seconds,
              (v) => setForm({ ...form, polling_seconds: v ? Number(v) : undefined }), { type: 'number', min: 10, max: 300, required: true })}
            <p className="text-xs text-text-secondary">Profiles speed up during incidents and back off after repeated failures. Alert rules count polls, so detection time can change.</p>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={form.poll_boost ?? Boolean(device.poll_boost_until && Date.parse(device.poll_boost_until) > updatedAt)}
                onChange={(e) => setForm({ ...form, poll_boost: e.target.checked })} />
              Investigate at 5 s for 10 minutes
            </label>
          </fieldset>

          {device.device_type !== 'snmp' && <div className="border-t border-border pt-3 space-y-1">
            <p className="text-xs text-text-muted mb-2">Leave blank to keep the current RouterOS login.</p>
            <div className="grid grid-cols-2 gap-3">
              {field('username', 'Username', form.username, (v) => setForm((f) => ({ ...f, username: v })), { placeholder: 'unchanged' })}
              {field('password', 'Password', form.password, (v) => setForm((f) => ({ ...f, password: v })), { type: 'password', placeholder: 'unchanged' })}
            </div>
          </div>}

          {device.device_type === 'routeros' && (
            <SshKeySelect
              tenantId={tenantId}
              value={form.ssh_credential_profile_id === undefined
                ? device.ssh_credential_profile_id ?? ''
                : form.ssh_credential_profile_id ?? ''}
              onChange={(id) => setForm((f) => ({ ...f, ssh_credential_profile_id: id || null }))}
            />
          )}

          <div className="border-t border-border pt-3">
            <p className="text-xs text-text-muted mb-2">GPS coordinates (optional)</p>
            <div className="grid grid-cols-2 gap-3">
              {field('latitude', 'Latitude', form.latitude ?? undefined, (v) => setForm((f) => ({ ...f, latitude: v ? parseFloat(v) : undefined })), { type: 'number', placeholder: '0.000000' })}
              {field('longitude', 'Longitude', form.longitude ?? undefined, (v) => setForm((f) => ({ ...f, longitude: v ? parseFloat(v) : undefined })), { type: 'number', placeholder: '0.000000' })}
            </div>
          </div>

          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={updateMutation.isPending}>
              {updateMutation.isPending ? 'Saving...' : 'Save Changes'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function TlsSecurityBadge({ tlsMode }: { tlsMode: string }) {
  const config: Record<string, { label: string; icon: React.ElementType; color: string }> = {
    portal_ca: { label: 'CA Verified', icon: ShieldCheck, color: 'text-success' },
    auto: { label: 'TLS, certificate pinned on first use', icon: Shield, color: 'text-warning' },
    insecure: { label: 'Insecure TLS', icon: ShieldAlert, color: 'text-warning' },
    plain: { label: 'Plain-Text', icon: ShieldOff, color: 'text-error' },
  }
  const c = config[tlsMode] ?? config.auto
  const Icon = c.icon
  return (
    <span className={cn('inline-flex items-center gap-1.5', c.color)}>
      <Icon className="size-4 shrink-0" aria-hidden />
      {c.label}
    </span>
  )
}

function TlsModeSelector({
  tenantId,
  deviceId,
  currentMode,
}: {
  tenantId: string
  deviceId: string
  currentMode: string
}) {
  const queryClient = useQueryClient()
  const trigger = useRef<HTMLButtonElement>(null)
  const [confirmPlain, setConfirmPlain] = useState(false)
  const [pendingMode, setPendingMode] = useState<string | null>(null)

  const updateMutation = useMutation({
    mutationFn: (mode: string) => devicesApi.update(tenantId, deviceId, { tls_mode: mode }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['device', tenantId, deviceId] })
      toast({ title: 'TLS mode updated' })
      setConfirmPlain(false)
      setPendingMode(null)
    },
    onError: () => toast({ title: 'Failed to update TLS mode', variant: 'destructive' }),
  })

  const handleChange = (value: string) => {
    if (value === 'plain') {
      setPendingMode(value)
      setConfirmPlain(true)
    } else {
      updateMutation.mutate(value)
    }
  }

  return (
    <>
      <Select value={currentMode} onValueChange={handleChange}>
        <SelectTrigger ref={trigger} className="h-7 text-xs w-36" data-testid="select-tls-mode">
          <SelectValue />
        </SelectTrigger>
        <SelectContent
          onKeyDown={(event) => {
            // The option has handled Enter. Don't also click Cancel in the warning it just opened.
            if (event.key === 'Enter') event.preventDefault()
          }}
        >
          <SelectItem value="auto">Auto (recommended)</SelectItem>
          <SelectItem value="portal_ca">CA Verified</SelectItem>
          <SelectItem value="insecure">Insecure TLS</SelectItem>
          <SelectItem value="plain">Plain-Text</SelectItem>
        </SelectContent>
      </Select>

      <Dialog open={confirmPlain} onOpenChange={setConfirmPlain}>
        <DialogContent
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            trigger.current?.focus()
          }}
        >
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-error">
              <ShieldOff className="h-5 w-5" />
              Enable Plain-Text Connection?
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-3 text-sm text-text-secondary">
            <DialogDescription>
              Plain-text mode sends credentials and all data unencrypted over the network.
              This is a serious security risk and should only be used for devices that
              do not support TLS at all.
            </DialogDescription>
            <div className="rounded border border-error/30 bg-error/5 px-3 py-2 text-xs text-error">
              Credentials will be transmitted in clear text. Anyone on the network
              can intercept them.
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmPlain(false)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={updateMutation.isPending}
              onClick={() => pendingMode && updateMutation.mutate(pendingMode)}
            >
              {updateMutation.isPending ? 'Saving...' : 'Enable Plain-Text'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function InfoRow({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-3 py-1 border-b border-border-subtle last:border-0">
      <span className="text-xs text-text-muted sm:w-24 flex-shrink-0">{label}</span>
      <span className="text-xs text-text-primary min-w-0 flex-1">{value ?? '—'}</span>
    </div>
  )
}

function DeviceDetailPage() {
  const { tenantId, deviceId } = Route.useParams()
  return <DeviceWorkspace key={tenantId + deviceId} />
}

function DeviceWorkspace() {
  const { tenantId, deviceId } = Route.useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const search = Route.useSearch()
  const requested = search.view ?? 'overview'
  const changeView = Route.useNavigate()
  const setActiveTab = (tab: string) => {
    void changeView({ search: { view: tab === 'overview' ? undefined : tab } })
    document.getElementById('main-content')?.scrollTo(0, 0)
  }
  const [editOpen, setEditOpen] = useState(false)
  const { data: device, dataUpdatedAt, isLoading, error, refetch } = useQuery({
    queryKey: ['device', tenantId, deviceId],
    queryFn: () => devicesApi.get(tenantId, deviceId),
    refetchInterval: 30_000,
  })
  const firing = useQuery({
    queryKey: ['device-alerts', tenantId, deviceId, 'firing'],
    queryFn: () => alertsApi.getAlerts(tenantId, {device_id:deviceId,status:'firing',per_page:200}),
    enabled: !!device,
    refetchInterval: 30_000,
  })

  // What the server says this person can do with this device. Asked once, with the device.
  // Until the answer or its failure is in, nothing it governs is asked for or shown.
  const { data: can, isPending: asking } = useQuery({
    queryKey: ['device-capabilities', tenantId, deviceId],
    queryFn: () => deviceCapabilitiesApi.get(tenantId, deviceId),
    enabled: !!device,
    staleTime: Infinity,
    retry: false,
  })

  const isRouterOS = !!device && (device.device_type ?? 'routeros') === 'routeros'
  const isSNMP = device?.device_type === 'snmp'


  // An old address of a router's configuration section is replaced by its place in Configure.
  const old = isRouterOS && OLD_ADDRESSES.includes(requested)
  const wanted = old ? 'configure' : requested
  const section = old ? (requested === 'setup' ? null : requested) : (search.section ?? null)
  useEffect(() => {
    if (old) void changeView({ search: requested === 'setup' ? { view: 'configure' } : { view: 'configure', section: requested }, replace: true })
  }, [old, requested, changeView])
  // Until the server answers, a router is taken to be configurable, as it was before there was an answer.
  const configurable = isRouterOS && offered(can, 'configuration')
  const activeTab = monitorTabs.includes(wanted) ||
    (isRouterOS && (wanted === 'configure' ? configurable : radioTabs.includes(wanted))) ? wanted : 'overview'
  const { data: backups } = useQuery({
    queryKey: ['config-backups', tenantId, deviceId],
    queryFn: () => configApi.listBackups(tenantId, deviceId),
    enabled: isRouterOS && !asking && offered(can, 'backups'),
  })

  // True if a pre-push backup was created within the last 30 minutes,
  // indicating a config push just happened. These are the same trigger types
  // the emergency-rollback endpoint will look for, so the banner is only shown
  // when that endpoint would actually find something to roll back to.
  // A checkpoint is not one of them: it saves no binary backup on the router,
  // which is what a rollback loads.
  const ROLLBACKABLE_TRIGGERS = ['pre-restore', 'pre-template-push']
  const hasRecentPushAlert = isRouterOS && (backups?.some((b) => {
    if (!ROLLBACKABLE_TRIGGERS.includes(b.trigger_type)) return false
    // created_at within last 30 minutes — compare timestamps without Date.now()
    const thirtyMinAgo = new Date()
    thirtyMinAgo.setMinutes(thirtyMinAgo.getMinutes() - 30)
    return new Date(b.created_at) > thirtyMinAgo
  }) ?? false)

  const { data: groups } = useQuery({
    queryKey: ['device-groups', tenantId],
    queryFn: () => deviceGroupsApi.list(tenantId),
    enabled: canWrite(user),
  })

  const { data: tags } = useQuery({
    queryKey: ['device-tags', tenantId],
    queryFn: () => deviceTagsApi.list(tenantId),
    enabled: canWrite(user),
  })

  const deleteMutation = useMutation({
    mutationFn: () => devicesApi.delete(tenantId, deviceId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['devices', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['tenants'] })
      toast({ title: 'Device deleted' })
      void navigate({ to: '/tenants/$tenantId/devices', params: { tenantId } })
    },
    onError: () => toast({ title: 'Failed to delete device', variant: 'destructive' }),
  })

  const addToGroupMutation = useMutation({
    mutationFn: (groupId: string) => devicesApi.addToGroup(tenantId, deviceId, groupId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['device', tenantId, deviceId] })
    },
    onError: () => toast({ title: 'Failed to add to group', variant: 'destructive' }),
  })

  const removeFromGroupMutation = useMutation({
    mutationFn: (groupId: string) => devicesApi.removeFromGroup(tenantId, deviceId, groupId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['device', tenantId, deviceId] })
    },
    onError: () => toast({ title: 'Failed to remove from group', variant: 'destructive' }),
  })

  const addTagMutation = useMutation({
    mutationFn: (tagId: string) => devicesApi.addTag(tenantId, deviceId, tagId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['device', tenantId, deviceId] })
    },
    onError: () => toast({ title: 'Failed to add tag', variant: 'destructive' }),
  })

  const removeTagMutation = useMutation({
    mutationFn: (tagId: string) => devicesApi.removeTag(tenantId, deviceId, tagId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['device', tenantId, deviceId] })
    },
    onError: () => toast({ title: 'Failed to remove tag', variant: 'destructive' }),
  })

  const handleDelete = async () => {
    if (await confirmAction(`Delete device "${device?.hostname}"? This cannot be undone.`, device?.hostname, 'Delete device')) {
      deleteMutation.mutate()
    }
  }

  if (isLoading) {
    return <DetailPageSkeleton />
  }

  if (!device) {
    if (isAxiosError(error) && error.response?.status === 404) return <p>Device not found</p>
    return <p role="alert">Unable to load device. <button className="underline" onClick={() => refetch()}>Retry</button></p>
  }

  const isProxmox = device.device_type === 'proxmox'
  const model = device.model ?? device.board_name
  const displayModel = shortModel(model)
  const header = (
    <header className="device-head">
      <div>
        <Link to="/devices" search={{ device: deviceId }} className="device-back">Devices</Link>
        <h1 data-testid="device-hostname">{device.hostname}</h1>
        <div className="device-facts">
          <DeviceStatus maintenance={device.in_maintenance} status={device.status} />
          {device.poll_error_kind === 'certificate_changed' && <span role="alert">Certificate changed</span>}
          <button type="button" onClick={() => isProxmox ? document.getElementById('device-alerts')?.scrollIntoView() : setActiveTab('alerts')}>
            {firing.isError ? 'Alerts unavailable' : firing.data ? counted(firing.data.total, 'active alert', 'active alerts') : 'Checking alerts…'}
          </button>
          <span title={model ?? undefined}>{displayModel ?? '—'}</span>
          {device.ip_address && <span>{device.ip_address}</span>}
          {isRouterOS && device.routeros_version && <span>RouterOS {device.routeros_version}</span>}
          {isSNMP && device.firmware_version && <span>v{device.firmware_version}</span>}
          {isProxmox && <span>Proxmox VE</span>}
          {device.unifi_linked && <span>UniFi</span>}
          {isSNMP && device.snmp_version && <span>SNMP {device.snmp_version}</span>}
          <span>Last seen {formatDateTime(device.last_seen)}</span>
          {/* Said here only when it is weak. Details says it either way. */}
          {isRouterOS && ['insecure', 'plain'].includes(device.tls_mode) && <TlsSecurityBadge tlsMode={device.tls_mode} />}
        </div>
      </div>
      <div className="device-acts">
        {isRouterOS && user?.role !== 'viewer' && !asking && offered(can, 'terminal') && (
          // The server lets a person use all three ways or none, so one answer decides.
          <Connect tenantId={tenantId} deviceId={deviceId} deviceName={device.hostname} winbox={device.routeros_version !== null} />
        )}
        {!isProxmox && canWrite(user) && (
          <DropdownMenu>
            <DropdownMenuTrigger aria-label={`More actions for ${device.hostname}`} className="device-more">
              <Ellipsis size={18} />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => setEditOpen(true)} data-testid="button-edit-device">Edit device</DropdownMenuItem>
              {canDelete(user) && (
                <DropdownMenuItem className="text-error" onSelect={() => void handleDelete()}>Delete device</DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
    </header>
  )

  if (isProxmox) {
    return <div className="w-full min-w-0 space-y-4" data-testid="device-detail">
      {header}
      <ProxmoxHistory url={'/api/tenants/' + tenantId + '/integrations/proxmox/device/' + deviceId} />
      <DeviceAlertsSection tenantId={tenantId} deviceId={deviceId} active />
      {canDelete(user) && <Button variant="outline" onClick={handleDelete}>Remove from fleet</Button>}
    </div>
  }

  const deviceGroupIds = new Set(device.groups.map((g) => g.id))
  const deviceTagIds = new Set(device.tags.map((t) => t.id))

  const availableGroups = groups?.filter((g) => !deviceGroupIds.has(g.id)) ?? []
  const availableTags = tags?.filter((t) => !deviceTagIds.has(t.id)) ?? []
  const groupsAndTags = (
    <>
      {/* Groups */}
      <div className="rounded-inset border border-border-default bg-panel px-3 py-2 space-y-3">
        <div className="flex items-center gap-2">
          <FolderOpen className="h-4 w-4 text-text-muted" />
          <h3 className="text-sm font-medium text-text-secondary">Groups</h3>
        </div>
        <div className="flex flex-wrap gap-2">
          {device.groups.map((group) => (
            <div
              key={group.id}
              className="flex items-center gap-1 text-xs border border-border-default rounded px-2 py-1"
            >
              {group.name}
              {canWrite(user) && (
                <button
                  onClick={() => removeFromGroupMutation.mutate(group.id)}
                  className="text-text-muted hover:text-text-secondary ml-1"
                  title="Remove from group"
                >
                  &times;
                </button>
              )}
            </div>
          ))}
          {device.groups.length === 0 && (
            <span className="text-xs text-text-muted">No groups assigned</span>
          )}
        </div>
        {canWrite(user) && availableGroups.length > 0 && (
          <div className="flex items-center gap-2">
            <Select onValueChange={(id) => addToGroupMutation.mutate(id)}>
              <SelectTrigger className="h-7 text-xs w-48">
                <SelectValue placeholder="Add to group..." />
              </SelectTrigger>
              <SelectContent>
                {availableGroups.map((g) => (
                  <SelectItem key={g.id} value={g.id}>
                    {g.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
      </div>

      {/* Tags */}
      <div className="rounded-inset border border-border-default bg-panel px-3 py-2 space-y-3">
        <div className="flex items-center gap-2">
          <Tag className="h-4 w-4 text-text-muted" />
          <h3 className="text-sm font-medium text-text-secondary">Tags</h3>
        </div>
        <div className="flex flex-wrap gap-2">
          {device.tags.map((tag) => (
            <div key={tag.id} className="flex items-center gap-1">
              <Badge color={tag.color}>
                {tag.name}
                {canWrite(user) && (
                  <button
                    onClick={() => removeTagMutation.mutate(tag.id)}
                    className="ml-1 opacity-60 hover:opacity-100"
                    title="Remove tag"
                  >
                    &times;
                  </button>
                )}
              </Badge>
            </div>
          ))}
          {device.tags.length === 0 && (
            <span className="text-xs text-text-muted">No tags assigned</span>
          )}
        </div>
        {canWrite(user) && availableTags.length > 0 && (
          <Select onValueChange={(id) => addTagMutation.mutate(id)}>
            <SelectTrigger className="h-7 text-xs w-48">
              <SelectValue placeholder="Add tag..." />
            </SelectTrigger>
            <SelectContent>
              {availableTags.map((t) => (
                <SelectItem key={t.id} value={t.id}>
                  {t.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </div>
    </>
  )

  return (
    <div className="w-full min-w-0 space-y-4" data-testid="device-detail">
      {header}

      {isRouterOS && !offered(can, 'configuration') && (
        <p role="status" className="text-sm text-text-secondary">Configuration is not available: {whyNot(can, 'configuration')}</p>
      )}

      {/* Pinned certificate / host key, and accepting a changed one (RouterOS only) */}
      {isRouterOS && (
        <DeviceIdentityPanel tenantId={tenantId} device={device} canAccept={canWrite(user)} />
      )}

      {/* Emergency rollback banner (RouterOS only) */}
      {isRouterOS && (
        <RollbackAlert
          tenantId={tenantId}
          deviceId={deviceId}
          deviceStatus={device.status}
          hasRecentPushAlert={hasRecentPushAlert}
        />
      )}

        <DeviceBody
          tenantId={tenantId}
          deviceId={deviceId}
          device={device}
          activeTab={activeTab}
          onTabChange={setActiveTab}
          section={section}
          onSectionChange={(next) => void changeView({ search: next ? { view: 'configure', section: next } : { view: 'configure' } })}
          configurable={configurable}
          overviewContent={isRouterOS ? (
            <>
              {/* Device info */}
              <div className="rounded-inset border border-border-default bg-panel px-3 py-1.5">
                <InfoRow label="Model" value={model} />
                <InfoRow label="RouterOS" value={device.routeros_version} />
                <InfoRow label="Firmware" value={device.firmware_version || '—'} />
                <InfoRow label="Uptime" value={formatUptime(device.uptime_seconds)} />
                <InfoRow label="Last Seen" value={formatDateTime(device.last_seen)} />
            {(isRouterOS || isSNMP) && <InfoRow label={isSNMP ? 'SNMP polling' : 'Polling'} value={pollingLabel(device, dataUpdatedAt)} />}
                <InfoRow label="Serial" value={device.serial_number || '—'} />
                <InfoRow label="SSH Port" value={String(device.ssh_port ?? 22)} />
                <InfoRow label="API Port" value={`${device.api_port} (plain) / ${device.api_ssl_port} (TLS)`} />
                <InfoRow
                  label="TLS Mode"
                  value={
                    <div className="flex items-center gap-2">
                      <TlsSecurityBadge tlsMode={device.tls_mode} />
                      {(user?.role === 'admin' || user?.role === 'super_admin') && (
                        <TlsModeSelector
                          tenantId={tenantId}
                          deviceId={device.id}
                          currentMode={device.tls_mode}
                        />
                      )}
                    </div>
                  }
                />
                <InfoRow label="Added" value={formatDate(device.created_at)} />
                <DevicePlace tenantId={tenantId} device={device} row={(label, value) => <InfoRow label={label} value={value} />} />
              </div>

              {groupsAndTags}
            </>
          ) : (
        <div className="space-y-3">
          {/* SNMP device system info */}
          <div className="rounded-inset border border-border-default bg-panel px-3 py-1.5">
            <InfoRow label="Hostname" value={device.hostname} />
            <InfoRow label="IP Address" value={device.ip_address} />
            <InfoRow label="Model" value={model} />
            <InfoRow label="Uptime" value={formatUptime(device.uptime_seconds)} />
            <InfoRow label="Last Seen" value={formatDateTime(device.last_seen)} />
            {(isRouterOS || isSNMP) && <InfoRow label={isSNMP ? 'SNMP polling' : 'Polling'} value={pollingLabel(device, dataUpdatedAt)} />}
            {device.unifi_linked && <InfoRow label="Controller" value="UniFi Network" />}
            {device.snmp_version && <InfoRow label="SNMP" value={device.snmp_version + ' · UDP ' + (device.snmp_port ?? 161)} />}
            <InfoRow label="Firmware" value={device.firmware_version ?? '\u2014'} />
            <InfoRow label="Added" value={formatDate(device.created_at)} />
            <DevicePlace tenantId={tenantId} device={device} row={(label, value) => <InfoRow label={label} value={value} />} />
          </div>

          {/* SNMP Profile info */}
          <SNMPMetricsSection tenantId={tenantId} deviceId={deviceId} snmpProfileId={device.snmp_profile_id} />

          {groupsAndTags}

        </div>
          )}
          alertsContent={
            <DeviceAlertsSection tenantId={tenantId} deviceId={deviceId} active={activeTab === 'alerts'} />
          }
        />

      {editOpen && canWrite(user) && (
        <EditDeviceDialog
          key={tenantId + '/' + device.id}
          updatedAt={dataUpdatedAt}
          device={device}
          tenantId={tenantId}
          open={editOpen}
          onOpenChange={setEditOpen}
        />
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Device Alerts Section
// ---------------------------------------------------------------------------

function timeAgo(dateStr: string): string {
  const diff = Date.now() - new Date(dateStr).getTime()
  const mins = Math.floor(diff / 60000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hours = Math.floor(mins / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.floor(hours / 24)
  return `${days}d ago`
}

function DeviceAlertsSection({
  tenantId,
  deviceId,
  active,
}: {
  tenantId: string
  deviceId: string
  active: boolean
}) {
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const [showResolved, setShowResolved] = useState(false)

  const { data: alertsData, isLoading } = useQuery({
    queryKey: ['device-alerts', tenantId, deviceId],
    queryFn: () => alertsApi.getDeviceAlerts(tenantId, deviceId, { per_page: 20 }),
    enabled: active,
    refetchInterval: active ? 30_000 : undefined,
  })

  const acknowledgeMutation = useMutation({
    mutationFn: (alertId: string) => alertsApi.acknowledgeAlert(tenantId, alertId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['device-alerts'] })
      void queryClient.invalidateQueries({ queryKey: ['alert-active-count'] })
      toast({ title: 'Alert acknowledged' })
    },
  })

  const silenceMutation = useMutation({
    mutationFn: ({ alertId, minutes }: { alertId: string; minutes: number }) =>
      alertsApi.silenceAlert(tenantId, alertId, minutes),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['device-alerts'] })
      void queryClient.invalidateQueries({ queryKey: ['alert-active-count'] })
      toast({ title: 'Alert silenced' })
    },
  })

  const alerts = alertsData?.items ?? []
  const current = useQuery({
    queryKey: ['device-alerts', tenantId, deviceId, 'firing'],
    queryFn: () => alertsApi.getAlerts(tenantId, {device_id:deviceId,status:'firing',per_page:200}),
    enabled: active,
    refetchInterval: active ? 30_000 : undefined,
  })
  const firingAlerts = current.data?.items ?? []
  const resolvedAlerts = alerts.filter((a) => a.status === 'resolved').slice(0, 5)

  if (current.isError) return <p role="alert">Unable to load active alerts. <button onClick={() => current.refetch()}>Retry</button></p>
  if (isLoading || current.isLoading) {
    return <TableSkeleton />
  }

  return (
    <div id="device-alerts" className="mt-4 space-y-4">
      {/* Active alerts */}
      <div>
        <h3 className="text-sm font-medium text-text-secondary mb-2 flex items-center gap-2">
          <BellRing className="h-4 w-4" />
          Active Alerts
          {firingAlerts.length > 0 && (
            <span className="bg-error/20 text-error text-xs px-1.5 rounded-full">
              {firingAlerts.length}
            </span>
          )}
        </h3>

        {firingAlerts.length === 0 ? (
          <div className="rounded-lg border border-border bg-panel p-6 text-center">
            <CheckCircle className="h-6 w-6 text-success/50 mx-auto mb-1" />
            <p className="text-xs text-text-muted">No active alerts for this device.</p>
          </div>
        ) : (
          <div className="rounded-lg border border-border bg-panel overflow-hidden">
            {firingAlerts.map((alert) => {
              const isSilenced =
                alert.silenced_until && new Date(alert.silenced_until) > new Date()
              return (
                <div
                  key={alert.id}
                  className="flex items-center gap-3 px-4 py-3 border-b border-border/50 last:border-0"
                >
                  <BellRing className="h-4 w-4 text-error flex-shrink-0" />
                  <Severity value={alert.severity} />
                  <div className="flex-1 min-w-0">
                    <span className="text-sm text-text-primary truncate block">
                      {alert.message ?? `${alert.metric} ${alert.value ?? ''}`}
                    </span>
                    <span className="text-xs text-text-muted">
                      {alert.rule_name && `${alert.rule_name} — `}
                      {alert.threshold != null &&
                        `${alert.value != null ? Number(alert.value).toFixed(1) : '?'} / ${alert.threshold}`}
                      {' — '}
                      {timeAgo(alert.fired_at)}
                      {isSilenced && ' (silenced)'}
                    </span>
                  </div>
                  {!alert.acknowledged_at && canWrite(user) && (
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 text-xs"
                      onClick={() => acknowledgeMutation.mutate(alert.id)}
                    >
                      Ack
                    </Button>
                  )}
                  {canWrite(user) && (
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button variant="ghost" size="sm" className="h-7 text-xs">
                          <BellOff className="h-3 w-3" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent>
                        <DropdownMenuItem
                          onClick={() =>
                            silenceMutation.mutate({ alertId: alert.id, minutes: 15 })
                          }
                        >
                          15 min
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          onClick={() =>
                            silenceMutation.mutate({ alertId: alert.id, minutes: 60 })
                          }
                        >
                          1 hour
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          onClick={() =>
                            silenceMutation.mutate({ alertId: alert.id, minutes: 240 })
                          }
                        >
                          4 hours
                        </DropdownMenuItem>
                        <DropdownMenuItem onClick={() => silenceMutation.mutate({alertId:alert.id, minutes:480})}>8 hours</DropdownMenuItem>
                        <DropdownMenuItem
                          onClick={() =>
                            silenceMutation.mutate({ alertId: alert.id, minutes: 1440 })
                          }
                        >
                          24 hours
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>

      {/* Resolved alerts */}
      {resolvedAlerts.length > 0 && (
        <div>
          <button
            onClick={() => setShowResolved((v) => !v)}
            className="text-sm font-medium text-text-muted hover:text-text-secondary flex items-center gap-2 mb-2"
          >
            <CheckCircle className="h-4 w-4" />
            Recent Resolved ({resolvedAlerts.length})
            <span className="text-xs">{showResolved ? '(hide)' : '(show)'}</span>
          </button>

          {showResolved && (
            <div className="rounded-lg border border-border bg-panel overflow-hidden">
              {resolvedAlerts.map((alert) => (
                <div
                  key={alert.id}
                  className="flex items-center gap-3 px-4 py-2 border-b border-border/50 last:border-0 opacity-60"
                >
                  <CheckCircle className="h-3.5 w-3.5 text-success flex-shrink-0" />
                  <Severity value={alert.severity} />
                  <span className="text-xs text-text-secondary flex-1 truncate">
                    {alert.message ?? alert.metric ?? 'System alert'}
                  </span>
                  <span className="text-xs text-text-muted">
                    {alert.resolved_at ? timeAgo(alert.resolved_at) : ''}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Link to full alerts page */}
      <div className="text-center">
        <Link
          to="/alerts" search={{device_id:deviceId}}
          className="text-xs text-info hover:text-accent"
        >
          All alerts for this device
        </Link>
      </div>
    </div>
  )
}
