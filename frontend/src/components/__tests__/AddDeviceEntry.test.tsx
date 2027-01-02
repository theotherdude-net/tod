import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@/test/test-utils'
import { AddDeviceForm } from '@/components/fleet/AddDeviceForm'
import { SetupWizard } from '@/components/setup/SetupWizard'
import { useAuth } from '@/lib/auth'
import { Route as AddRoute } from '@/routes/_authenticated/tenants/$tenantId/devices/add'
import { Route as ScanRoute } from '@/routes/_authenticated/tenants/$tenantId/devices/scan'
import { Route as AdoptRoute } from '@/routes/_authenticated/tenants/$tenantId/devices/adopt'

const calls = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  scan: vi.fn(),
  tenants: vi.fn(),
  navigate: vi.fn(),
}))
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    devicesApi: { ...actual.devicesApi, create: calls.create, get: calls.get, scan: calls.scan },
    tenantsApi: {
      ...actual.tenantsApi,
      list: calls.tenants,
      get: vi.fn().mockResolvedValue({ id: 'org-1', name: 'Example Networks' }),
    },
    vpnApi: { ...actual.vpnApi, getConfig: vi.fn().mockResolvedValue(null) },
    credentialProfilesApi: { ...actual.credentialProfilesApi, list: vi.fn().mockResolvedValue([]) },
  }
})
vi.mock('@/components/ui/toast', () => ({ toast: vi.fn() }))
vi.mock('@tanstack/react-router', () => ({
  createFileRoute: () => (options: object) => ({
    options,
    useParams: () => ({ tenantId: 'org-1' }),
    useSearch: () => ({}),
  }),
  useNavigate: () => calls.navigate,
  Link: ({ children }: { children: React.ReactNode }) => <a href="/">{children}</a>,
}))
vi.mock('@/components/fleet/AdoptionWizard', () => ({
  AdoptionWizard: () => <p>Adoption steps</p>,
}))

const QUESTION = 'What are you adding?'
const CHOICES = ['A device by address', 'A controller', 'A network to scan']
const CHANGE = 'Change what you are adding'

function signIn(role: string) {
  useAuth.setState({
    user: {
      id: 'user-1',
      email: 'person@example.com',
      name: 'Person',
      role,
      tenant_id: role === 'super_admin' ? null : 'org-1',
      auth_version: 1,
    },
    isAuthenticated: true,
    isLoading: false,
  })
}
const open = (role: string) => {
  signIn(role)
  return render(<AddDeviceForm tenantId="org-1" open onClose={vi.fn()} />)
}
const choice = (name: string) => screen.getByRole('button', { name })

beforeEach(() => {
  Object.values(calls).forEach((call) => call.mockReset())
  calls.tenants.mockResolvedValue([])
})
afterEach(() => {
  cleanup()
  useAuth.setState(useAuth.getInitialState())
})

describe('Add device opens on one question', () => {
  it('asks what is being added and shows no form until a choice is made', () => {
    open('operator')
    const group = screen.getByRole('group', { name: QUESTION })
    const offered = within(group).getAllByRole('button')
    expect(offered).toHaveLength(CHOICES.length)
    offered.forEach((button, i) => expect(button).toHaveAccessibleName(CHOICES[i]))
    expect(screen.queryByLabelText('IP Address *')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Network CIDR')).not.toBeInTheDocument()
  })

  it('says in one line what each choice does and what it needs', () => {
    open('super_admin')
    expect(choice('A device by address')).toHaveAccessibleDescription(
      'TOD connects to one RouterOS or SNMP device and starts polling it. Needs its IP address and a device credential.',
    )
    expect(choice('A controller')).toHaveAccessibleDescription(
      'TOD reads the devices a UniFi or Proxmox VE controller manages. Needs a read-only API key or token from the controller.',
    )
    expect(choice('A network to scan')).toHaveAccessibleDescription(
      'TOD finds RouterOS devices only, by their API ports 8728 and 8729. Needs an address range of up to 4096 addresses and a RouterOS login.',
    )
  })
})

describe('each choice opens the form that exists today', () => {
  it('a device by address: the RouterOS and SNMP forms', async () => {
    open('operator')
    await userEvent.click(choice('A device by address'))
    expect(screen.getByRole('tab', { name: 'RouterOS' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'SNMP' })).toBeInTheDocument()
    expect(screen.getByLabelText('IP Address *')).toHaveFocus()
    expect(screen.queryByRole('group', { name: QUESTION })).not.toBeInTheDocument()
  })

  it('a network to scan: the scan form, then its result list', async () => {
    calls.scan.mockResolvedValue({
      cidr: '192.0.2.0/24',
      total_scanned: 254,
      total_discovered: 1,
      discovered: [
        { ip_address: '192.0.2.7', hostname: 'edge-7', api_port_open: true, api_ssl_port_open: false },
      ],
    })
    open('operator')
    await userEvent.click(choice('A network to scan'))
    const range = screen.getByLabelText('Network CIDR')
    expect(range).toHaveFocus()
    await userEvent.type(range, '192.0.2.0/24{Enter}')
    expect(await screen.findByText('192.0.2.7')).toBeInTheDocument()
    expect(calls.scan).toHaveBeenCalledWith('org-1', '192.0.2.0/24')
    expect(screen.getByText(/of 254 addresses scanned/)).toBeInTheDocument()
  })

  it('a controller: the UniFi and Proxmox setup that Integrations uses', async () => {
    // The token field is offered only on a secure page, which the test page does not claim to be.
    vi.stubGlobal('isSecureContext', true)
    open('super_admin')
    await userEvent.click(choice('A controller'))
    expect(screen.getByRole('button', { name: 'Connect UniFi' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Connect Proxmox VE' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Connect Proxmox VE' }))
    expect(await screen.findByLabelText('Cluster name')).toBeInTheDocument()
    vi.unstubAllGlobals()
  })

  it('goes back to the question, with focus on the choice that was left', async () => {
    open('operator')
    await userEvent.click(choice('A network to scan'))
    await userEvent.click(screen.getByRole('button', { name: CHANGE }))
    expect(screen.getByRole('group', { name: QUESTION })).toBeInTheDocument()
    expect(choice('A network to scan')).toHaveFocus()
    expect(screen.queryByLabelText('Network CIDR')).not.toBeInTheDocument()
  })
})

describe('a choice the person may not use is shown with the reason and who can', () => {
  it.each(['tenant_admin', 'operator'])('%s: the controller choice names a super admin and does not open', async (role) => {
    open(role)
    const controller = choice('A controller')
    expect(controller).toHaveAttribute('aria-disabled', 'true')
    expect(controller).toHaveAccessibleDescription(/Only a super admin can connect a controller\.$/)
    await userEvent.click(controller)
    expect(screen.queryByRole('button', { name: 'Connect UniFi' })).not.toBeInTheDocument()
    expect(screen.getByRole('group', { name: QUESTION })).toBeInTheDocument()
    for (const name of ['A device by address', 'A network to scan'])
      expect(choice(name)).not.toHaveAttribute('aria-disabled')
  })

  it('a viewer sees all three, none opens, and each says who can', async () => {
    open('viewer')
    for (const name of ['A device by address', 'A network to scan']) {
      expect(choice(name)).toHaveAttribute('aria-disabled', 'true')
      expect(choice(name)).toHaveAccessibleDescription(/Only an operator or an administrator can add devices\.$/)
      await userEvent.click(choice(name))
    }
    expect(choice('A controller')).toHaveAccessibleDescription(/Only a super admin can connect a controller\.$/)
    expect(screen.queryByLabelText('IP Address *')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Network CIDR')).not.toBeInTheDocument()
  })

  it('keeps an unavailable choice reachable by keyboard so its reason can be read', async () => {
    open('tenant_admin')
    choice('A device by address').focus()
    await userEvent.tab()
    expect(choice('A controller')).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByRole('group', { name: QUESTION })).toBeInTheDocument()
  })
})

describe('keyboard only', () => {
  it('opens a choice with Enter and leaves focus inside what opened', async () => {
    open('super_admin')
    await waitFor(() => expect(choice('A device by address')).toHaveFocus())
    await userEvent.tab()
    await userEvent.keyboard('{Enter}')
    // Nothing in the controller choice takes focus by itself, so the way back holds it.
    expect(screen.getByRole('button', { name: CHANGE })).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(choice('A controller')).toHaveFocus()
    await userEvent.tab()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByLabelText('Network CIDR')).toHaveFocus()
  })
})

describe('the old addresses', () => {
  const page = (route: { options: object }) => {
    const Page = (route.options as { component: React.ComponentType }).component
    signIn('operator')
    return render(<Page />)
  }

  it('/devices/add opens Add device on its question', async () => {
    page(AddRoute)
    expect(await screen.findByRole('dialog', { name: 'Add Device' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: QUESTION })).toBeInTheDocument()
  })

  it('/devices/scan opens the scan form', () => {
    page(ScanRoute)
    expect(screen.getByLabelText('Network CIDR')).toBeInTheDocument()
  })

  it('/devices/adopt opens adoption', () => {
    page(AdoptRoute)
    expect(screen.getByText('Adoption steps')).toBeInTheDocument()
  })
})

describe('first-run setup, step 2', () => {
  const step2 = async () => {
    signIn('super_admin')
    calls.tenants.mockResolvedValue([{ id: 'org-1', name: 'Example Networks' }])
    render(<SetupWizard />)
    return screen.findByLabelText('IP Address *')
  }

  it('opens on the device-by-address form, not on the question', async () => {
    await step2()
    expect(screen.getByRole('tab', { name: 'RouterOS' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'SNMP' })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: QUESTION })).not.toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('is the same component: the other two choices are one step away', async () => {
    await step2()
    await userEvent.click(screen.getByRole('button', { name: CHANGE }))
    const group = screen.getByRole('group', { name: QUESTION })
    for (const name of CHOICES) expect(within(group).getByRole('button', { name })).toBeInTheDocument()
    await userEvent.click(choice('A controller'))
    expect(screen.getByRole('button', { name: 'Connect UniFi' })).toBeInTheDocument()
  })

  it('adds the device to the organization just named and moves on to Verify', async () => {
    calls.create.mockResolvedValue({ id: 'device-1', hostname: 'edge-1' })
    calls.get.mockReturnValue(new Promise(() => {}))
    const address = await step2()
    await userEvent.type(address, '192.0.2.1')
    await userEvent.type(screen.getByLabelText('Username *'), 'example-user')
    await userEvent.type(screen.getByLabelText('Password *'), 'example-password')
    expect(screen.getByLabelText('API Connection')).toHaveValue('verify_first')
    const fingerprint = screen.getByLabelText(/SHA-256 certificate fingerprint/)
    expect(fingerprint).toBeRequired()
    await userEvent.type(fingerprint, 'ab'.repeat(32))
    await userEvent.click(screen.getByRole('button', { name: 'Add Device' }))
    await waitFor(() => expect(calls.create).toHaveBeenCalledWith('org-1', expect.objectContaining({
      ip_address: '192.0.2.1', device_type: 'routeros', username: 'example-user',
      tls_mode: 'verify_first', expected_certificate_sha256: 'ab'.repeat(32),
    })))
    // A blank display name is sent as blank: the server then names the device from the router's
    // identity, or from its address when the router reports none.
    expect(calls.create.mock.calls[0][1].hostname).toBeUndefined()
    expect(await screen.findByText('Reading the saved device…')).toBeInTheDocument()
    expect(calls.get).toHaveBeenCalledWith('org-1', 'device-1')
  })

  it('can be skipped from the form and from the question', async () => {
    await step2()
    await userEvent.click(screen.getByRole('button', { name: 'Skip' }))
    expect(calls.navigate).toHaveBeenCalledWith({ to: '/' })
    calls.navigate.mockReset()
    await userEvent.click(screen.getByRole('button', { name: CHANGE }))
    await userEvent.click(screen.getByRole('button', { name: 'Skip' }))
    expect(calls.navigate).toHaveBeenCalledWith({ to: '/' })
  })
})
