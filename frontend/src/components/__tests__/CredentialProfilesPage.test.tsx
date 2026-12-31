import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@/test/test-utils'
import { CredentialProfilesPage } from '@/components/settings/CredentialProfilesPage'
import { useAuth } from '@/lib/auth'

const calls = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
  confirm: vi.fn(),
  success: vi.fn(),
  error: vi.fn(),
}))
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    api: { ...actual.api, get: vi.fn().mockResolvedValue({ data: [] }) },
    credentialProfilesApi: {
      ...actual.credentialProfilesApi,
      list: calls.list,
      create: calls.create,
      update: calls.update,
      delete: calls.remove,
    },
  }
})
vi.mock('sonner', () => ({ toast: { success: calls.success, error: calls.error } }))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: calls.confirm }))
vi.mock('@/components/fleet/IntegrationPreview', () => ({ IntegrationPreview: () => null }))
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: React.ReactNode }) => <a href="/">{children}</a>,
}))

const saved = [
  { id: 'cp-1', name: 'Core routers', description: 'Read only', credential_type: 'routeros', device_count: 2 },
  { id: 'cp-2', name: 'Switches', description: null, credential_type: 'snmp_v2c', device_count: 1 },
]

async function show(role = 'tenant_admin') {
  useAuth.setState({
    user: { id: 'u', email: 'person@example.com', name: 'Person', role, tenant_id: 'org-1', auth_version: 1 },
    isAuthenticated: true,
    isLoading: false,
  })
  render(<CredentialProfilesPage tenantId="org-1" />)
  await screen.findByText('Core routers')
}
// The select scrolls its focused option into view, which the test page does not implement.
async function pick(label: string, option: string) {
  screen.getByLabelText(label).focus()
  await userEvent.keyboard('{ArrowDown}')
  await userEvent.click(await screen.findByRole('option', { name: option }))
}
const field = (label: string | RegExp) => screen.getByLabelText(label)

beforeEach(() => {
  Object.values(calls).forEach((call) => call.mockReset())
  calls.list.mockResolvedValue(saved)
  HTMLElement.prototype.scrollIntoView ??= vi.fn()
})
afterEach(() => {
  cleanup()
  useAuth.setState(useAuth.getInitialState())
})

describe('creating a credential profile in Settings', () => {
  it('opens on RouterOS with its fields and will not save without a name', async () => {
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    const dialog = screen.getByRole('dialog', { name: 'New device credential' })
    expect(within(dialog).getByLabelText('Type')).toHaveTextContent('RouterOS')
    for (const label of ['Name', /^Description/, 'Username', 'Password'])
      expect(within(dialog).getByLabelText(label)).toBeInTheDocument()
    expect(field('Password')).toHaveAttribute('type', 'password')
    expect(screen.queryByLabelText('Community String')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Create device credential' })).toBeDisabled()
  })

  it('sends what was typed, leaves out blanks, says so, closes and reads the list again', async () => {
    calls.create.mockResolvedValue({ id: 'cp-9', name: 'Edge', credential_type: 'routeros', device_count: 0 })
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    await userEvent.type(field('Name'), 'Edge')
    await userEvent.type(field('Username'), 'example-user')
    await userEvent.type(field('Password'), 'example-password')
    await userEvent.click(screen.getByRole('button', { name: 'Create device credential' }))
    await waitFor(() => expect(calls.create).toHaveBeenCalledOnce())
    expect(calls.create).toHaveBeenCalledWith('org-1', {
      name: 'Edge', credential_type: 'routeros', username: 'example-user', password: 'example-password',
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(calls.success).toHaveBeenCalledWith('Device credential created')
    expect(calls.list.mock.calls.length).toBeGreaterThan(1)
    expect(document.body).not.toHaveTextContent('example-password')
    expect(screen.queryByDisplayValue('example-password')).not.toBeInTheDocument()
  })

  it('offers a community for SNMP v2c', async () => {
    calls.create.mockResolvedValue({})
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    await pick('Type', 'SNMP v2c')
    expect(screen.queryByLabelText('Username')).not.toBeInTheDocument()
    await userEvent.type(field('Name'), 'Printers')
    await userEvent.type(field('Community String'), 'example-community')
    await userEvent.click(screen.getByRole('button', { name: 'Create device credential' }))
    await waitFor(() => expect(calls.create).toHaveBeenCalledWith('org-1', {
      name: 'Printers', credential_type: 'snmp_v2c', community: 'example-community',
    }))
  })

  it('offers SNMP v3 fields by security level', async () => {
    calls.create.mockResolvedValue({})
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    await pick('Type', 'SNMP v3')
    expect(field('Security Level')).toHaveTextContent('No Auth, No Privacy')
    expect(screen.queryByLabelText('Auth Passphrase')).not.toBeInTheDocument()
    await pick('Security Level', 'Auth, No Privacy')
    expect(field('Auth Protocol')).toHaveTextContent('SHA256')
    expect(screen.queryByLabelText('Privacy Passphrase')).not.toBeInTheDocument()
    await pick('Security Level', 'Auth and Privacy')
    expect(field('Privacy Protocol')).toHaveTextContent('AES128')
    await userEvent.type(field('Name'), 'Core v3')
    await userEvent.type(field('Security Name'), 'example-user')
    await userEvent.type(field('Auth Passphrase'), 'example-auth-phrase')
    await userEvent.type(field('Privacy Passphrase'), 'example-priv-phrase')
    await userEvent.click(screen.getByRole('button', { name: 'Create device credential' }))
    await waitFor(() => expect(calls.create).toHaveBeenCalledWith('org-1', {
      name: 'Core v3', credential_type: 'snmp_v3', username: 'example-user',
      security_level: 'auth_priv',
      auth_passphrase: 'example-auth-phrase', priv_passphrase: 'example-priv-phrase',
    }))
  })

  it.each([
    [{ response: { data: { detail: 'A profile with this name already exists' } } }, 'A profile with this name already exists'],
    [new Error('network'), 'Failed to save device credential'],
  ])('reports a refusal once, in the form, and keeps what was typed', async (failure, words) => {
    calls.create.mockRejectedValue(failure)
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    await userEvent.type(field('Name'), 'Edge')
    await userEvent.click(screen.getByRole('button', { name: 'Create device credential' }))
    const dialog = screen.getByRole('dialog', { name: 'New device credential' })
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(words)
    expect(calls.error).not.toHaveBeenCalled()
    expect(field('Name')).toHaveValue('Edge')
    expect(calls.success).not.toHaveBeenCalled()
  })

  it('creates nothing on Cancel and opens empty the next time', async () => {
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    await userEvent.type(field('Name'), 'Edge')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(calls.create).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    expect(field('Name')).toHaveValue('')
  })
})

describe('changing the kind of credential before saving', () => {
  it('sends nothing typed for a kind that is no longer chosen', async () => {
    calls.create.mockResolvedValue({})
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    await userEvent.type(field('Name'), 'Printers')
    await userEvent.type(field(/^Description/), 'Second floor')
    await userEvent.type(field('Username'), 'example-user')
    await userEvent.type(field('Password'), 'example-password')
    await pick('Type', 'SNMP v2c')
    await userEvent.type(field('Community String'), 'example-community')
    await userEvent.click(screen.getByRole('button', { name: 'Create device credential' }))
    await waitFor(() => expect(calls.create).toHaveBeenCalledOnce())
    // The name and description belong to every kind and are kept.
    expect(calls.create).toHaveBeenCalledWith('org-1', {
      name: 'Printers', description: 'Second floor', credential_type: 'snmp_v2c', community: 'example-community',
    })
  })

  it('shows the fields of the new kind empty, also after going back', async () => {
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    await userEvent.type(field('Username'), 'example-user')
    await userEvent.type(field('Password'), 'example-password')
    await pick('Type', 'SNMP v3')
    expect(field('Security Name')).toHaveValue('')
    await pick('Type', 'RouterOS')
    expect(field('Username')).toHaveValue('')
    expect(field('Password')).toHaveValue('')
  })

  it('sends no passphrase for an SNMP v3 security level that does not use one', async () => {
    calls.create.mockResolvedValue({})
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'New device credential' }))
    await pick('Type', 'SNMP v3')
    await userEvent.type(field('Name'), 'Core v3')
    await userEvent.type(field('Security Name'), 'example-user')
    await pick('Security Level', 'Auth and Privacy')
    await userEvent.type(field('Auth Passphrase'), 'example-auth-phrase')
    await userEvent.type(field('Privacy Passphrase'), 'example-priv-phrase')
    await pick('Security Level', 'Auth, No Privacy')
    await userEvent.click(screen.getByRole('button', { name: 'Create device credential' }))
    await waitFor(() => expect(calls.create).toHaveBeenCalledWith('org-1', {
      name: 'Core v3', credential_type: 'snmp_v3', username: 'example-user',
      security_level: 'auth_no_priv', auth_passphrase: 'example-auth-phrase',
    }))
  })
})

describe('editing and deleting a credential profile in Settings', () => {
  it('opens with the saved name and description, the type fixed and no secret', async () => {
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'Edit Core routers' }))
    expect(screen.getByRole('dialog', { name: 'Edit device credential' })).toBeInTheDocument()
    expect(field('Name')).toHaveValue('Core routers')
    expect(field(/^Description/)).toHaveValue('Read only')
    expect(field('Type')).toBeDisabled()
    expect(field('Username')).toHaveValue('')
    expect(field('Password')).toHaveValue('')
    expect(field('Password')).toHaveAttribute('placeholder', 'Leave blank to keep current')
  })

  it('sends the change to that profile and says so', async () => {
    calls.update.mockResolvedValue({})
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'Edit Switches' }))
    await userEvent.type(field('Community String'), 'example-community')
    await userEvent.click(screen.getByRole('button', { name: 'Update device credential' }))
    await waitFor(() => expect(calls.update).toHaveBeenCalledWith('org-1', 'cp-2', {
      name: 'Switches', credential_type: 'snmp_v2c', community: 'example-community',
    }))
    await waitFor(() => expect(calls.success).toHaveBeenCalledWith('Device credential updated'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(calls.create).not.toHaveBeenCalled()
  })

  it.each([[true, 1], [false, 0]])('deletes only after confirmation (%s)', async (answer, times) => {
    calls.confirm.mockResolvedValue(answer)
    calls.remove.mockResolvedValue(undefined)
    await show()
    await userEvent.click(screen.getByRole('button', { name: 'Delete Core routers' }))
    await waitFor(() => expect(calls.confirm).toHaveBeenCalledOnce())
    await waitFor(() => expect(calls.remove).toHaveBeenCalledTimes(times))
    if (times) expect(calls.remove).toHaveBeenCalledWith('org-1', 'cp-1')
  })

  it('shows a viewer the list without the controls', async () => {
    await show('viewer')
    expect(screen.queryByRole('button', { name: 'New device credential' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit Core routers' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete Core routers' })).not.toBeInTheDocument()
  })
})
