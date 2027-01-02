import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { AddDeviceForm } from '@/components/fleet/AddDeviceForm'
import { useAuth } from '@/lib/auth'

type Saved = { id: string; name: string; credential_type: string }
const calls = vi.hoisted(() => ({
  createDevice: vi.fn(),
  createCredential: vi.fn(),
  saved: [] as { id: string; name: string; credential_type: string }[],
}))
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    api: { ...actual.api, post: vi.fn().mockRejectedValue(new Error('no interface answer in this test')) },
    devicesApi: { ...actual.devicesApi, create: calls.createDevice },
    vpnApi: { ...actual.vpnApi, getConfig: vi.fn().mockResolvedValue(null) },
    credentialProfilesApi: {
      ...actual.credentialProfilesApi,
      // What the server holds: a credential appears in the list once it has been created.
      list: vi.fn(async (_tenant: string, type?: string) =>
        calls.saved.filter((c: Saved) => !type || c.credential_type === type)),
      create: calls.createCredential,
    },
  }
})
vi.mock('@/components/ui/toast', () => ({ toast: vi.fn() }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const NEW = 'New device credential'

function open(role: string) {
  useAuth.setState({
    user: { id: 'u', email: 'person@example.com', name: 'Person', role, tenant_id: 'org-1', auth_version: 1 },
    isAuthenticated: true,
    isLoading: false,
  })
  return render(<AddDeviceForm tenantId="org-1" open onClose={vi.fn()} />)
}
async function snmpForm() {
  await userEvent.click(screen.getByRole('button', { name: 'A device by address' }))
  await userEvent.click(screen.getByRole('tab', { name: 'SNMP' }))
  return screen.findByLabelText('IP Address *')
}
const inner = () => screen.getByRole('region', { name: NEW })
const fill = (input: HTMLElement, value: string) => fireEvent.change(input, { target: { value } })

beforeEach(() => {
  calls.saved.length = 0
  calls.createDevice.mockReset().mockResolvedValue({ id: 'device-1', hostname: 'switch-1' })
  // The server answers with the saved credential and never with its secret.
  calls.createCredential.mockReset().mockImplementation(async (_tenant: string, data: Saved) => {
    const made = { id: 'cp-new', name: data.name, credential_type: data.credential_type }
    calls.saved.push(made)
    return made
  })
  HTMLElement.prototype.scrollIntoView ??= vi.fn()
})
afterEach(() => {
  cleanup()
  useAuth.setState(useAuth.getInitialState())
})

describe('an SNMP device when no credential is saved', () => {
  it('an operator adds a switch without leaving the dialog', async () => {
    open('operator')
    fill(await snmpForm(), '192.0.2.10')
    expect(screen.queryByText(/Settings/)).not.toBeInTheDocument()
    expect(screen.getByText('No SNMP device credential is saved yet.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: NEW }))
    const type = within(inner()).getByLabelText('Type')
    expect(type).toHaveTextContent('SNMP v2c')
    await waitFor(() => expect(type).toHaveFocus())
    fill(within(inner()).getByLabelText('Name'), 'Access switches')
    fill(within(inner()).getByLabelText('Community String'), 'example-community')
    await userEvent.click(within(inner()).getByRole('button', { name: 'Create device credential' }))

    await waitFor(() => expect(screen.queryByRole('region', { name: NEW })).not.toBeInTheDocument())
    expect(calls.createCredential).toHaveBeenCalledWith('org-1', {
      name: 'Access switches', credential_type: 'snmp_v2c', community: 'example-community',
    })
    // Back on the device form: the address is as typed and the new credential is chosen.
    expect(screen.getByRole('dialog', { name: 'Add Device' })).toBeInTheDocument()
    expect(screen.getByLabelText('IP Address *')).toHaveValue('192.0.2.10')
    expect(screen.getByLabelText('Device credential *')).toHaveTextContent('Access switches')

    await userEvent.click(screen.getByRole('button', { name: 'Add Device' }))
    await waitFor(() => expect(calls.createDevice).toHaveBeenCalledWith('org-1', expect.objectContaining({
      ip_address: '192.0.2.10', device_type: 'snmp', snmp_version: 'v2c', credential_profile_id: 'cp-new',
    })))
  })

  it('offers only the SNMP kinds, and RouterOS only on the RouterOS form', async () => {
    open('operator')
    await snmpForm()
    await userEvent.click(screen.getByRole('button', { name: NEW }))
    within(inner()).getByLabelText('Type').focus()
    await userEvent.keyboard('{ArrowDown}')
    expect((await screen.findAllByRole('option')).map((o) => o.textContent)).toEqual(['SNMP v2c', 'SNMP v3'])
  })

  it('does not show the secret again after it is saved', async () => {
    open('operator')
    await snmpForm()
    await userEvent.click(screen.getByRole('button', { name: NEW }))
    fill(within(inner()).getByLabelText('Name'), 'Access switches')
    fill(within(inner()).getByLabelText('Community String'), 'example-community')
    await userEvent.click(within(inner()).getByRole('button', { name: 'Create device credential' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: NEW })).not.toBeInTheDocument())
    expect(document.body).not.toHaveTextContent('example-community')
    expect(screen.queryByDisplayValue('example-community')).not.toBeInTheDocument()
    // Opening the form again starts empty.
    await userEvent.click(screen.getByRole('button', { name: NEW }))
    expect(within(inner()).getByLabelText('Community String')).toHaveValue('')
  })
})

describe('leaving the credential form', () => {
  it('Cancel creates nothing, keeps the typed address and returns focus to where it was opened', async () => {
    open('operator')
    fill(await snmpForm(), '192.0.2.10')
    fill(screen.getByLabelText('Display Name'), 'Floor 2')
    await userEvent.click(screen.getByRole('button', { name: NEW }))
    fill(within(inner()).getByLabelText('Name'), 'Half typed')
    await userEvent.click(within(inner()).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('region', { name: NEW })).not.toBeInTheDocument()
    expect(calls.createCredential).not.toHaveBeenCalled()
    expect(screen.getByRole('tab', { name: 'SNMP' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByLabelText('IP Address *')).toHaveValue('192.0.2.10')
    expect(screen.getByLabelText('Display Name')).toHaveValue('Floor 2')
    expect(screen.getByRole('button', { name: NEW })).toHaveFocus()
  })

  it('shows a refusal in the words the server used, announced, and keeps what was typed', async () => {
    calls.createCredential.mockReset().mockRejectedValue({
      response: { data: { detail: 'A credential profile named "Access switches" already exists' } },
    })
    open('operator')
    await snmpForm()
    await userEvent.click(screen.getByRole('button', { name: NEW }))
    fill(within(inner()).getByLabelText('Name'), 'Access switches')
    await userEvent.click(within(inner()).getByRole('button', { name: 'Create device credential' }))
    expect(await within(inner()).findByRole('alert')).toHaveTextContent(
      'A credential profile named "Access switches" already exists',
    )
    expect(within(inner()).getByLabelText('Name')).toHaveValue('Access switches')
  })
})

describe('a RouterOS device', () => {
  it('creates a RouterOS credential in place and adds the router with it', async () => {
    open('operator')
    await userEvent.click(screen.getByRole('button', { name: 'A device by address' }))
    fill(screen.getByLabelText('IP Address *'), '192.0.2.1')
    await userEvent.click(screen.getByRole('button', { name: 'Use a device credential' }))
    await userEvent.click(screen.getByRole('button', { name: NEW }))
    // One kind fits here, so there is nothing to choose.
    expect(within(inner()).queryByLabelText('Type')).not.toBeInTheDocument()
    fill(within(inner()).getByLabelText('Name'), 'Core routers')
    fill(within(inner()).getByLabelText('Username'), 'example-user')
    fill(within(inner()).getByLabelText('Password'), 'example-password')
    await userEvent.click(within(inner()).getByRole('button', { name: 'Create device credential' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: NEW })).not.toBeInTheDocument())
    expect(calls.createCredential).toHaveBeenCalledWith('org-1', {
      name: 'Core routers', credential_type: 'routeros', username: 'example-user', password: 'example-password',
    })
    expect(screen.getByLabelText('IP Address *')).toHaveValue('192.0.2.1')
    expect(screen.getByLabelText('Device credential *')).toHaveTextContent('Core routers')
    expect(document.body).not.toHaveTextContent('example-password')
    fill(screen.getByLabelText(/SHA-256 certificate fingerprint/), 'cd'.repeat(32))
    await userEvent.click(screen.getByRole('button', { name: 'Add Device' }))
    await waitFor(() => expect(calls.createDevice).toHaveBeenCalledWith('org-1', expect.objectContaining({
      ip_address: '192.0.2.1', device_type: 'routeros', credential_profile_id: 'cp-new',
      tls_mode: 'verify_first', expected_certificate_sha256: 'cd'.repeat(32),
    })))
    expect(calls.createDevice.mock.calls[0][1]).not.toHaveProperty('password')
  })

  it('keeps the typed one-off username and password as the first offer', async () => {
    open('operator')
    await userEvent.click(screen.getByRole('button', { name: 'A device by address' }))
    expect(screen.getByLabelText('Username *')).toBeInTheDocument()
    expect(screen.getByLabelText('Password *')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: NEW })).not.toBeInTheDocument()
  })
})

describe('who may create a credential here', () => {
  it('a viewer cannot reach the credential form', async () => {
    open('viewer')
    await userEvent.click(screen.getByRole('button', { name: 'A device by address' }))
    expect(screen.queryByRole('button', { name: NEW })).not.toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'SNMP' })).not.toBeInTheDocument()
  })
})

describe('keyboard only', () => {
  it('opens, fills and saves the credential without a pointer', async () => {
    open('operator')
    await snmpForm()
    screen.getByRole('button', { name: NEW }).focus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(within(inner()).getByLabelText('Type')).toHaveFocus())
    await userEvent.tab()
    expect(within(inner()).getByLabelText('Name')).toHaveFocus()
    await userEvent.keyboard('Access switches')
    await userEvent.tab()
    await userEvent.tab()
    expect(within(inner()).getByLabelText('Community String')).toHaveFocus()
    await userEvent.keyboard('example-community')
    await userEvent.tab()
    await userEvent.tab()
    expect(within(inner()).getByRole('button', { name: 'Create device credential' })).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(calls.createCredential).toHaveBeenCalledOnce())
    await waitFor(() => expect(screen.getByRole('button', { name: NEW })).toHaveFocus())
  })
})
