import { useEffect, type ReactNode } from 'react'
import { Link, useRouter, useRouterState } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { ChevronsUpDown, CircleUserRound, Moon, Search, Settings, Sun } from 'lucide-react'
import { RugLogo } from '@/components/brand/RugLogo'
import { useCommandPalette } from '@/components/command-palette/useCommandPalette'
import { NativeSelect } from '@/components/ui/native-select'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useEventStreamContext } from '@/contexts/EventStreamContext'
import { tenantsApi } from '@/lib/api'
import { isSuperAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'
import { APP_VERSION } from '@/lib/version'
import { locate, usePlaces } from './places'
import './shell.css'

const SYSTEM_TENANT_ID = '00000000-0000-0000-0000-000000000000'

export function TopBar({ alertBadge }: { alertBadge: ReactNode }) {
  const places = usePlaces()
  const path = useRouterState({ select: (s) => s.location.pathname })
  const search = useCommandPalette((s) => s.setOpen)
  const { theme, setTheme } = useUIStore()
  const current = locate(places, path).place?.name
  const settings = places[places.length - 1]
  const next = theme === 'dark' ? 'light' : 'dark'
  return (
    <header className="topbar">
      <div className="topbar-start">
        <Link to="/" aria-label="The Other Dude, overview" className="topbar-mark">
          <RugLogo size={26} />
        </Link>
        <Organization path={path} />
      </div>
      <nav aria-label="Main" className="topbar-places">
        {places.slice(0, -1).map((place) => (
          <Link
            key={place.name}
            to={place.pages[0].href}
            data-testid={`place-${place.name.toLowerCase()}`}
            aria-current={current === place.name ? 'page' : undefined}
          >
            {place.name}
            {place.name === 'Overview' && alertBadge}
          </Link>
        ))}
      </nav>
      <div className="topbar-tools">
        <StreamState />
        <button type="button" aria-label="Search" title="Search (⌘K or Ctrl K)" onClick={() => search(true)}>
          <Search size={19} aria-hidden />
        </button>
        <button
          type="button"
          aria-label={`Use ${next} appearance`}
          title={`Use ${next} appearance`}
          onClick={() => setTheme(next)}
        >
          {next === 'light' ? <Sun size={19} aria-hidden /> : <Moon size={19} aria-hidden />}
        </button>
        <Link
          to={settings.pages[0].href}
          aria-label="Settings"
          title="Settings"
          data-testid="place-settings"
          aria-current={current === 'Settings' ? 'page' : undefined}
        >
          <Settings size={19} aria-hidden />
        </Link>
        <Account />
      </div>
    </header>
  )
}

function StreamState() {
  const selected = useUIStore((s) => s.selectedTenantId)
  const { user } = useAuth()
  const { connectionState } = useEventStreamContext()
  if (!(isSuperAdmin(user) ? selected : user?.tenant_id)) return null
  const live = connectionState === 'connected'
  // Working is the normal state and says so quietly. Anything else is in words.
  return (
    <span role="status" title="Event stream" className={`topbar-stream ${live ? 'text-success' : 'text-warning'}`}>
      <span aria-hidden className="topbar-dot" />
      <span className={live ? 'sr-only max-[900px]:not-sr-only' : 'capitalize'}>{live ? 'Live' : connectionState}</span>
    </span>
  )
}

function Organization({ path }: { path: string }) {
  const router = useRouter()
  const { user } = useAuth()
  const admin = isSuperAdmin(user)
  const selected = useUIStore((s) => s.selectedTenantId)
  const choose = useUIStore((s) => s.setSelectedTenantId)
  const matches = useRouterState({ select: (s) => s.matches })
  const { data } = useQuery({ queryKey: ['tenants'], queryFn: tenantsApi.list, enabled: admin })
  const organizations = data?.filter((t) => t.id !== SYSTEM_TENANT_ID)

  // Follow the organization a link opened, and choose the only one there is.
  const linked = (matches.find((m) => 'tenantId' in m.params)?.params as { tenantId?: string } | undefined)?.tenantId
  const only = organizations?.length === 1 ? organizations[0].id : null
  useEffect(() => {
    if (!admin) return
    if (linked && linked !== selected) choose(linked)
    else if (!linked && only && !selected) choose(only)
  }, [admin, linked, only, selected, choose])

  if (!admin) {
    const label = user?.name ?? user?.email
    return <span className="topbar-org topbar-name" title={label}>{label}</span>
  }
  return (
    <span className="topbar-org">
      <NativeSelect
        aria-label="Choose organization"
        value={selected ?? ''}
        onChange={async (e) => {
          const next = e.target.value || null
          if (path.startsWith('/tenants/')) {
            await router.navigate({ to: '/' })
            if (router.state.location.pathname !== '/') return
          }
          choose(next)
        }}
      >
        {organizations?.length !== 1 && <option value="">All organizations</option>}
        {organizations?.map((t) => (
          <option key={t.id} value={t.id}>{t.name}</option>
        ))}
      </NativeSelect>
      <ChevronsUpDown size={14} aria-hidden />
    </span>
  )
}

function Account() {
  const { user, logout } = useAuth()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button type="button" aria-label="Account" title={user?.email}>
          <CircleUserRound size={20} aria-hidden />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-56">
        <DropdownMenuLabel className="truncate font-normal text-text-secondary">{user?.email}</DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link to="/about" className="flex justify-between gap-4">
            About <span className="text-text-muted">{APP_VERSION}</span>
          </Link>
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => { void logout() }}>
          Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
