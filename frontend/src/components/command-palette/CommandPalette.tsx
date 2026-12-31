import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { Command, defaultFilter } from 'cmdk'
import { DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { useNavigate } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Network,
  Monitor,
  MapPin,
  Terminal,
  FileCode,
  Download,
  Bell,
  BellRing,
  Calendar,
  ListChecks,
  Users,
  Building2,
  Settings,
  Search,
  LayoutDashboard,
  Moon,
  Sun,
} from 'lucide-react'
import { useCommandPalette } from './useCommandPalette'
import { canWrite, useAuth, isSuperAdmin, isTenantAdmin } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { metricsApi, type FleetDevice } from '@/lib/api'
import { alertsApi } from '@/lib/alertsApi'
import { confirmAction } from '@/components/ui/confirm-action'
import { toast } from '@/components/ui/toast'

const TerminalSession = lazy(async () => ({
  default: (await import('@/components/fleet/SSHTerminal')).SSHTerminal,
}))

interface PageCommand {
  label: string
  href: string
  icon: React.FC<{ className?: string }>
  description?: string
  /** Earlier names that must keep finding this page. */
  aliases?: string[]
  visible: boolean
}

const REVIEW_ALERTS = 'review unacknowledged alerts'
const pageValue = (page: PageCommand) => `${page.label} ${page.description ?? ''}`

export function CommandPalette() {
  const { user } = useAuth()
  const selected = useUIStore(s => s.selectedTenantId)
  const tenant = isSuperAdmin(user) ? selected : user?.tenant_id
  return <ScopedPalette key={JSON.stringify([user?.id, tenant])} />
}

function ScopedPalette() {
  const [target, connect] = useState<FleetDevice | null>(null)
  const { open, setOpen } = useCommandPalette()
  // Global Cmd+K / Ctrl+K listener
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || (e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.closest('input,textarea,select,.xterm,[role=dialog]')))) return
      if (e.key === 'k'  && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        setOpen(!open)
      }
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [open, setOpen])

  if (target) return (
    <Suspense fallback={<span role="status">Loading terminal…</span>}>
      <TerminalSession tenantId={target.tenant_id} deviceId={target.id}
        deviceName={target.hostname} onSessionClose={() => connect(null)} />
    </Suspense>
  )
  return open ? <PaletteContents connect={connect} /> : null
}

function PaletteContents({ connect }: { connect: (target: FleetDevice) => void }) {
  const client = useQueryClient()
  const { open, setOpen } = useCommandPalette()
  const navigate = useNavigate()
  const { user } = useAuth()
  const { theme, setTheme, selectedTenantId } = useUIStore()
  const [input, setInput] = useState('')
  const [term, setTerm] = useState('')
  const [highlight, setHighlight] = useState('')
  const movedByHand = useRef(false)
  const tenant = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  useEffect(() => {
    const timer = setTimeout(() => setTerm(input.trim()), 200)
    return () => clearTimeout(timer)
  }, [input])
  const canSearch = !!tenant || isSuperAdmin(user)
  const ready = open && !!term && term === input.trim() && canSearch
  const ack = /^ack(?:\s+(.+))?$/i.exec(term)
  const shortcut = /^(.+?)\s+(health|traffic|alerts|details|ssh)$/i.exec(term)
  const ssh = shortcut?.[2].toLowerCase() === 'ssh'
  const incidents = useQuery({
    queryKey: ['alerts', tenant, 'palette', ack?.[1]],
    enabled: ready && !!ack && !!tenant && canWrite(user),
    queryFn: () => alertsApi.getAlerts(tenant!, {
      status: 'firing', acknowledged: false, q: ack?.[1], per_page: 5,
    }),
    retry: false,
  })
  const lookup = shortcut?.[1] ?? term
  const search = useQuery({
    queryKey: ['palette-devices', tenant, lookup],
    queryFn: ({ signal }) => metricsApi.workspace(tenant, { mode: 'devices', term: lookup }, signal),
    enabled: ready && !ack,
    retry: false,
    gcTime: 0,
  })
  const matches = ready && !ack ? (search.data?.directory.items ?? []).filter(d =>
    !ssh || (canWrite(user) && tenant === d.tenant_id && d.device_type === 'routeros' && d.status === 'online')
  ) : []

  // Build page commands based on user role
  const pageCommands: PageCommand[] = useMemo(
    () => [
      {
        label: 'Overview',
        href: '/',
        icon: LayoutDashboard,
        description: 'Fleet overview',
        visible: true,
      },
      {
        label: 'Devices',
        href: '/devices',
        icon: Monitor,
        description: 'Device list',
        visible: true,
      },
      {
        label: 'Sites',
        aliases: ['Add site', 'New site'],
        href: `/tenants/${tenant ?? ''}/sites`,
        icon: Building2,
        description: 'Towers, rooftops and offices',
        visible: !!tenant,
      },
      {
        label: 'Topology',
        aliases: ['Network'],
        href: '/topology',
        icon: Network,
        description: 'Topology and dependencies',
        visible: true,
      },
      {
        label: 'Map',
        href: '/map',
        icon: MapPin,
        description: 'Network map',
        visible: true,
      },
      {
        label: 'Configuration',
        aliases: ['Config Editor'],
        href: '/config-editor',
        icon: Terminal,
        description: 'Device configuration',
        visible: true,
      },
      {
        label: 'RouterOS Templates',
        href: '/templates',
        icon: FileCode,
        description: 'Config templates',
        visible: true,
      },
      {
        label: 'Firmware',
        href: '/firmware',
        icon: Download,
        description: 'RouterOS firmware management',
        visible: true,
      },
      {
        label: 'Alerts',
        href: '/alerts',
        icon: Bell,
        description: 'Active alerts',
        visible: true,
      },
      {
        label: 'Incidents',
        href: '/incidents',
        icon: BellRing,
        description: 'What happened, what changed, what helped',
        visible: true,
      },
      {
        label: 'Checks',
        href: '/checks',
        icon: ListChecks,
        description: 'Service checks from the server and remote pollers',
        visible: true,
      },
      {
        label: 'Alert Rules',
        href: '/alert-rules',
        icon: BellRing,
        description: 'Alert rule configuration',
        visible: true,
      },
      {
        label: 'Maintenance',
        href: '/maintenance',
        icon: Calendar,
        description: 'Planned work windows',
        visible: true,
      },
      {
        label: 'Users & access',
        aliases: ['Users'],
        href: `/tenants/${user?.tenant_id ?? ''}/users`,
        icon: Users,
        description: 'User management',
        visible: isTenantAdmin(user) && !!user?.tenant_id,
      },
      {
        label: 'Organizations',
        href: '/tenants',
        icon: Building2,
        description: 'Organization management',
        visible: isSuperAdmin(user) || isTenantAdmin(user),
      },
      {
        label: 'Settings',
        href: '/settings',
        icon: Settings,
        description: 'Application settings',
        visible: true,
      },
    ],
    [user, tenant],
  )

  const handleSelect = (href: string) => {
    setOpen(false)
    void navigate({ to: href })
  }

  const visiblePages = pageCommands.filter((p) => p.visible)

  // cmdk picks the first match while only pages are listed and keeps it when devices arrive.
  // Move to the first result, unless the person moved the highlight or typed that page's name.
  const typed = input.trim().toLowerCase()
  const pageNamed = !!typed && visiblePages.some(page => pageValue(page) === highlight &&
    [page.label, ...(page.aliases ?? [])].some(name => name.toLowerCase().startsWith(typed)))
  const lookingUp = canSearch && !!typed && (!ready || (!ack && search.isPending))
  const firstResult = ready && ack ? REVIEW_ALERTS : matches[0]?.id
  useEffect(() => {
    if (firstResult && !movedByHand.current && !pageNamed) setHighlight(firstResult)
    // Only the arrival of results moves the highlight, never a later change of the highlight.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [firstResult, term])

  const itemClass =
    'flex items-center gap-3 px-2 py-2 rounded-lg text-sm text-text-secondary cursor-pointer data-[selected=true]:bg-accent-soft data-[selected=true]:text-accent'
  const groupHeadingClass =
    '[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-text-muted [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider'

  return (
    <Command.Dialog
      open={open}
      onOpenChange={setOpen}
      label="Command Menu"
      value={highlight}
      onValueChange={setHighlight}
      // Every device the server returned is a match, so they keep the server's order.
      filter={(value, search, keywords) =>
        keywords?.[0] === search.trim() ? 1 : defaultFilter(value, search, keywords)}
      onKeyDown={(e) => {
        if (/^(Arrow(Up|Down)|Home|End)$/.test(e.key) || (e.ctrlKey && /^[njpk]$/.test(e.key))) movedByHand.current = true
        // Until the devices are in, the highlight is only a guess: do not open it.
        if (e.key === 'Enter' && lookingUp && !movedByHand.current && !pageNamed) e.preventDefault()
      }}
      overlayClassName="fixed inset-0 z-50 bg-background/80 backdrop-blur-sm"
      contentClassName="fixed left-1/2 top-[10dvh] -translate-x-1/2 z-50 w-full max-w-lg"
    >
      <DialogTitle className="sr-only">Command palette</DialogTitle>
      <DialogDescription className="sr-only">
        Find pages, actions and devices. Use the arrow keys to select and Enter to open.
      </DialogDescription>
      <div className="rounded-lg border border-border bg-panel overflow-hidden">
        <div className="flex items-center gap-2 px-4 border-b border-border">
          <Search className="h-4 w-4 text-text-muted flex-shrink-0" />
          <Command.Input
            placeholder="Search pages, devices, actions..."
            value={input}
            onValueChange={(text) => {
              movedByHand.current = false
              setInput(text)
            }}
            maxLength={255}
            className="w-full py-3 text-sm bg-transparent text-text-primary placeholder:text-text-muted outline-none"
          />
        </div>
        <Command.List onPointerMove={() => { movedByHand.current = true }} className="max-h-[min(20rem,calc(80dvh-6rem))] overflow-y-auto p-2">
          <Command.Empty className="px-4 py-6 text-center text-sm text-text-muted">
            {input.trim() && (!ready || search.isPending)
              ? 'Searching devices…'
              : search.isError
                ? 'Device search unavailable'
                : ssh ? 'Select an organization and an online RouterOS device with operator access.' : 'No results found.'}
          </Command.Empty>

          {ready && ack && (
            <Command.Group heading="Alerts" className={groupHeadingClass}>
              <Command.Item
                value={REVIEW_ALERTS}
                keywords={[term]}
                className={itemClass}
                onSelect={() => {
                  setOpen(false)
                  void navigate({ to: '/alerts', search: { acknowledged: false, q: ack[1] } })
                }}
              >
                Review unacknowledged alerts{ack[1] && ` matching “${ack[1]}”`}
              </Command.Item>
              {tenant && canWrite(user) && incidents.data?.items.map(event => (
                <Command.Item key={event.id} value={event.id} keywords={[term]} className={itemClass}
                  onSelect={async () => {
                    setOpen(false)
                    if (!await confirmAction(`Acknowledge ${event.device_hostname ?? event.device_id} · ${event.message ?? event.metric}?`, undefined, 'Acknowledge')) return
                    try {
                      await alertsApi.acknowledgeAlert(tenant, event.id)
                      for (const key of ['alerts', 'alert-active-count']) void client.invalidateQueries({queryKey: [key]})
                      toast({ title: 'Alert acknowledged' })
                    } catch {
                      toast({ title: 'Could not acknowledge alert', variant: 'destructive' })
                    }
                  }}>
                  Acknowledge {event.device_hostname} · {event.message ?? event.metric}
                </Command.Item>
              ))}
            </Command.Group>
          )}
          {matches.length > 0 && (
            <Command.Group heading={shortcut ? 'Device actions' : 'Devices'} className={groupHeadingClass}>
              {matches.map((device) => (
                <Command.Item
                  key={device.id}
                  value={device.id}
                  keywords={[term, device.hostname, device.ip_address]}
                  onSelect={() => {
                    setOpen(false)
                    if (ssh) return connect(device)
                    void navigate({
                      to: '/tenants/$tenantId/devices/$deviceId',
                      params: { tenantId: device.tenant_id, deviceId: device.id },
                      search: { view: shortcut?.[2].toLowerCase() ?? 'overview' },
                    })
                  }}
                  className={itemClass}
                >
                  <Monitor className="h-4 w-4 flex-shrink-0" />
                  <span className="min-w-0 truncate">
                    {device.hostname}{shortcut && ` · ${shortcut[2].toLowerCase()}`}
                    {!tenant && <small className="block">{device.tenant_name}</small>}
                  </span>
                  <span className="ml-auto text-xs text-text-muted font-mono">{device.ip_address}</span>
                </Command.Item>
              ))}
            </Command.Group>
          )}

          {!shortcut && matches.length === 1 && (
            <Command.Group heading={matches[0].hostname} className={groupHeadingClass}>
              {['health','traffic','alerts'].map(view => (
                <Command.Item key={view} value={view + '-' + matches[0].id} className={itemClass}
                  keywords={[term, matches[0].hostname, view]} onSelect={()=>{
                    setOpen(false)
                    void navigate({to:'/tenants/$tenantId/devices/$deviceId',params:{tenantId:matches[0].tenant_id,deviceId:matches[0].id},search:{view}})
                  }}>Open {view} for {matches[0].hostname}</Command.Item>
              ))}
            </Command.Group>
          )}
          {/* Pages group */}
          <Command.Group heading="Pages" className={groupHeadingClass}>
            {visiblePages.map((page) => {
              const Icon = page.icon
              return (
                <Command.Item
                  key={page.label}
                  value={pageValue(page)}
                  keywords={page.aliases}
                  onSelect={() => handleSelect(page.href)}
                  className={itemClass}
                >
                  <Icon className="h-4 w-4 flex-shrink-0" />
                  <span>{page.label}</span>
                  {page.description && (
                    <span className="ml-auto text-xs text-text-muted">{page.description}</span>
                  )}
                </Command.Item>
              )
            })}
          </Command.Group>

          {/* Actions group */}
          <Command.Group heading="Actions" className={groupHeadingClass}>
            <Command.Item
              value="toggle dark light mode theme Beacon Sonar"
              onSelect={() => {
                setTheme(theme === 'dark' ? 'light' : 'dark')
                setOpen(false)
              }}
              className={itemClass}
            >
              {theme === 'dark' ? (
                <Sun className="h-4 w-4 flex-shrink-0" />
              ) : (
                <Moon className="h-4 w-4 flex-shrink-0" />
              )}
              <span>
                Switch to {theme === 'dark' ? 'Beacon · light mode' : 'Sonar · dark mode'}
              </span>
            </Command.Item>
          </Command.Group>
        </Command.List>

        {/* Footer with shortcut hints */}
        <div className="flex items-center justify-between px-4 py-2 border-t border-border text-xs text-text-muted">
          <span>Navigate with arrow keys</span>
          <span>⌘K / Ctrl+K</span>
        </div>
      </div>
    </Command.Dialog>
  )
}
