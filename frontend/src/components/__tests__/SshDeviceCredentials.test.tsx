import { type ReactNode } from 'react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { AddDeviceForm } from '@/components/fleet/AddDeviceForm'
import { CredentialProfilesPage } from '@/components/settings/CredentialProfilesPage'
import { useAuth } from '@/lib/auth'
import { api } from '@/lib/api'
import { Route } from '@/routes/_authenticated/tenants/$tenantId/devices/$deviceId'

const calls = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  replace: vi.fn(),
  add: vi.fn(),
  edit: vi.fn(),
}))
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    devicesApi: { ...actual.devicesApi, create: calls.add, update: calls.edit },
    credentialProfilesApi: {
      ...actual.credentialProfilesApi,
      list: calls.list,
      create: calls.create,
      update: calls.replace,
    },
    vpnApi: { ...actual.vpnApi, getConfig: vi.fn().mockResolvedValue(null) },
  }
})
vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children?: ReactNode }) => <a>{children}</a>,
}))
vi.mock('@/components/ui/toast', () => ({ toast: vi.fn() }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/components/fleet/IntegrationPreview', () => ({ IntegrationPreview: () => null }))

const key = {
  id: 'ssh',
  name: 'Field backup',
  credential_type: 'ssh_key',
  ssh_public_key_fingerprint: 'SHA256:example',
  description: null,
  device_count: 2,
}
const poll = {
  id: 'poll',
  name: 'Polling',
  credential_type: 'routeros',
  description: null,
  device_count: 1,
}
const router = {
  id: 'router',
  hostname: 'Edge',
  ip_address: '192.0.2.5',
  device_type: 'routeros',
  status: 'online',
  tags: [],
  groups: [],
  ssh_port: 2222,
  api_port: 8728,
  api_ssl_port: 8729,
  credential_profile_id: poll.id,
  ssh_credential_profile_id: key.id,
}
const field = (name: string | RegExp) => screen.getByLabelText(name)
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const fill = (name: string | RegExp, value: string) =>
  fireEvent.change(field(name), { target: { value } })

beforeEach(() => {
  useAuth.setState({
    user: {
      id: 'u',
      email: 'operator@example.org',
      name: 'Operator',
      role: 'tenant_admin',
      tenant_id: 'east',
      auth_version: 1,
    },
    isAuthenticated: true,
    isLoading: false,
  })
  calls.list.mockImplementation(async (_tenant: string, type?: string) =>
    [key, poll].filter((p) => !type || p.credential_type === type),
  )
  calls.create.mockResolvedValue({ ...key, name: 'New login', id: 'added' })
  calls.replace.mockResolvedValue(key)
  calls.add.mockResolvedValue(router)
  calls.edit.mockResolvedValue(router)
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.endsWith('/credential-assignments')) return { data: [router] }
    if (url.endsWith('/alerts')) return { data: { items: [], total: 0 } }
    if (url.endsWith('/devices/router')) return { data: router }
    return { data: [] }
  })
  HTMLElement.prototype.scrollIntoView ??= vi.fn()
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

async function newKey() {
  const result = render(<CredentialProfilesPage tenantId="east" />)
  await userEvent.click(await screen.findByRole('button', { name: 'New device credential' }))
  field('Type').focus()
  await userEvent.keyboard('{ArrowDown}')
  await userEvent.click(await screen.findByRole('option', { name: 'SSH key' }))
  fill('Name', 'New login')
  fill('SSH username', 'backup')
  return result
}

it('saves a file with its passphrase once and keeps secrets out of the query cache', async () => {
  const { queryClient } = await newKey()
  expect(button('Create device credential')).toBeDisabled()
  await userEvent.upload(field('Private key file'), new File(['file-fixture'], 'id_ed25519'))
  fill(/Key passphrase/, 'file-phrase')
  await userEvent.click(button('Create device credential'))
  await waitFor(() =>
    expect(calls.create).toHaveBeenCalledWith('east', {
      name: 'New login',
      credential_type: 'ssh_key',
      username: 'backup',
      private_key: 'file-fixture',
      key_passphrase: 'file-phrase',
    }),
  )
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const cached = JSON.stringify(
    queryClient
      .getMutationCache()
      .getAll()
      .map((m) => m.state),
  )
  for (const value of ['file-fixture', 'file-phrase']) {
    expect(cached).not.toContain(value)
    expect(document.body).not.toHaveTextContent(value)
  }
})

it('refuses a public or oversized file and switches to pasted multiline text', async () => {
  await newKey()
  await userEvent.upload(field('Private key file'), new File(['public'], 'id_ed25519.pub'))
  expect(await screen.findByRole('alert')).toHaveTextContent(/public key/i)
  await userEvent.upload(field('Private key file'), new File(['x'.repeat(65537)], 'large'))
  expect(await screen.findByRole('alert')).toHaveTextContent(/64 KiB/)
  expect(button('Create device credential')).toBeDisabled()
  await userEvent.click(button('Paste private key'))
  fill('Private key', 'line one\nline two')
  await userEvent.click(field(/Use a fallback password/))
  fill('Fallback password', 'optional')
  await userEvent.click(button('Create device credential'))
  await waitFor(() =>
    expect(calls.create).toHaveBeenCalledWith('east', {
      name: 'New login',
      credential_type: 'ssh_key',
      username: 'backup',
      private_key: 'line one\nline two',
      password: 'optional',
    }),
  )
})

it('identifies the key and both assignments, and renames without replacing secrets', async () => {
  render(<CredentialProfilesPage tenantId="east" />)
  expect(await screen.findByText(key.ssh_public_key_fingerprint)).toBeInTheDocument()
  const row = (await screen.findByText('Edge')).closest('li')
  expect(row).toHaveTextContent('Polling')
  expect(row).toHaveTextContent('Field backup')
  await userEvent.click(button('Edit Field backup'))
  expect(screen.queryByLabelText('Private key file')).toBeNull()
  fill('Name', 'Renamed')
  await userEvent.click(button('Update device credential'))
  await waitFor(() => expect(calls.replace).toHaveBeenCalledWith('east', 'ssh', { name: 'Renamed' }))
})

it('requires an explicit replacement, shows its impact and lets the operator correct an error', async () => {
  render(<CredentialProfilesPage tenantId="east" />)
  await userEvent.click(await screen.findByRole('button', { name: 'Edit Field backup' }))
  await userEvent.click(button('Replace key'))
  expect(screen.getByRole('dialog')).toHaveTextContent('2 devices')
  expect(button('Replace SSH key')).toBeDisabled()
  fill('SSH username', 'new-user')
  await userEvent.click(button('Paste private key'))
  fill('Private key', 'key-fixture')
  calls.replace.mockRejectedValueOnce({ response: { data: { detail: 'Check the passphrase.' } } })
  await userEvent.click(button('Replace SSH key'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Check the passphrase.')
  fill(/Key passphrase/, 'corrected')
  await userEvent.click(button('Replace SSH key'))
  await waitFor(() =>
    expect(calls.replace).toHaveBeenLastCalledWith('east', 'ssh', {
      name: key.name,
      credential_type: 'ssh_key',
      username: 'new-user',
      private_key: 'key-fixture',
      key_passphrase: 'corrected',
    }),
  )
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

it('adds a router with a distinct key and polling profile and keeps SSH out of SNMP', async () => {
  render(<AddDeviceForm tenantId="east" open onClose={vi.fn()} />)
  await userEvent.click(button('A device by address'))
  await userEvent.click(screen.getByRole('tab', { name: 'SNMP' }))
  expect(screen.queryByLabelText('SSH key')).toBeNull()
  await userEvent.click(screen.getByRole('tab', { name: 'RouterOS' }))
  fill('IP Address *', router.ip_address)
  await userEvent.click(button('Use a device credential'))
  field('Device credential *').focus()
  await userEvent.keyboard('{ArrowDown}')
  await userEvent.click(await screen.findByRole('option', { name: 'Polling' }))
  const selector = field('SSH key')
  expect(within(selector).queryByText('Polling')).toBeNull()
  await userEvent.selectOptions(selector, key.id)
  expect(await screen.findByText(key.ssh_public_key_fingerprint)).toBeInTheDocument()
  fill(/SHA-256 certificate fingerprint/, 'ab'.repeat(32))
  await userEvent.click(button('Add Device'))
  await waitFor(() =>
    expect(calls.add).toHaveBeenCalledWith(
      'east',
      expect.objectContaining({
        credential_profile_id: poll.id,
        ssh_credential_profile_id: key.id,
        tls_mode: 'verify_first',
        expected_certificate_sha256: 'ab'.repeat(32),
      }),
    ),
  )
  expect(calls.add.mock.calls[0][1]).not.toHaveProperty('private_key')
})

it('creates the first key while adding a device without losing the inline login', async () => {
  calls.list.mockResolvedValue([])
  render(<AddDeviceForm tenantId="east" open onClose={vi.fn()} />)
  await userEvent.click(button('A device by address'))
  fill('IP Address *', router.ip_address)
  fill('Username *', 'api')
  fill('Password *', 'only-for-polling')
  await userEvent.click(button('New SSH key'))
  fill('Name', 'New login')
  fill('SSH username', 'backup')
  await userEvent.click(button('Paste private key'))
  fill('Private key', 'key-fixture')
  await userEvent.click(button('Create device credential'))
  await waitFor(() => expect(field('SSH key')).toHaveValue('added'))
  fill(/SHA-256 certificate fingerprint/, 'bc'.repeat(32))
  await userEvent.click(button('Add Device'))
  await waitFor(() =>
    expect(calls.add).toHaveBeenCalledWith(
      'east',
      expect.objectContaining({
        username: 'api',
        password: 'only-for-polling',
        ssh_credential_profile_id: 'added',
        tls_mode: 'verify_first',
        expected_certificate_sha256: 'bc'.repeat(32),
      }),
    ),
  )
})

it.each([true, false])('sends an explicit null only on removal (clear = %s)', async (clear) => {
  vi.spyOn(Route, 'useParams').mockReturnValue({ tenantId: 'east', deviceId: 'router' } as never)
  vi.spyOn(Route, 'useSearch').mockReturnValue({ view: 'overview' } as never)
  vi.spyOn(Route, 'useNavigate').mockReturnValue(vi.fn() as never)
  const Page = Route.options.component as () => ReactNode
  render(<Page />)
  await userEvent.click(await screen.findByRole('button', { name: 'More actions for Edge' }))
  await userEvent.click(await screen.findByText('Edit device'))
  expect(await screen.findByLabelText('SSH key')).toHaveValue(key.id)
  if (clear) await userEvent.selectOptions(field('SSH key'), '')
  await userEvent.click(button('Save Changes'))
  await waitFor(() => expect(calls.edit).toHaveBeenCalledTimes(1))
  const payload = calls.edit.mock.calls[0][2]
  expect(payload).not.toHaveProperty('credential_profile_id')
  expect(payload).not.toHaveProperty('password')
  if (clear) expect(payload.ssh_credential_profile_id).toBeNull()
  else expect(payload).not.toHaveProperty('ssh_credential_profile_id')
})

it('does not send a fallback password once disabled or echo a structured API error', async () => {
  await newKey()
  await userEvent.click(button('Paste private key'))
  fill('Private key', 'test-body')
  await userEvent.click(field(/Use a fallback password/))
  fill('Fallback password', 'discard-this')
  await userEvent.click(field(/Use a fallback password/))
  calls.create.mockRejectedValueOnce({ response: { data: { detail: [{ input: 'sensitive-value' }] } } })
  await userEvent.click(button('Create device credential'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to save device credential')
  expect(document.body).not.toHaveTextContent('sensitive-value')
  expect(calls.create.mock.calls[0][1]).not.toHaveProperty('password')
  await userEvent.click(button('Cancel'))
  await userEvent.click(button('New device credential'))
  expect(screen.queryByLabelText('Private key')).toBeNull()
  expect(field('Name')).toHaveValue('')
})

it('keeps the key out of a RouterOS credential after switching type', async () => {
  await newKey()
  await userEvent.click(button('Paste private key'))
  fill('Private key', 'test-body')
  fill(/Key passphrase/, 'test-phrase')
  field('Type').focus()
  await userEvent.keyboard('{ArrowDown}')
  await userEvent.click(await screen.findByRole('option', { name: 'RouterOS' }))
  expect(field('Username')).toHaveValue('')
  fill('Username', 'poll')
  fill('Password', 'test-only')
  await userEvent.click(button('Create device credential'))
  await waitFor(() =>
    expect(calls.create).toHaveBeenCalledWith('east', {
      name: 'New login',
      username: 'poll',
      password: 'test-only',
      credential_type: 'routeros',
    }),
  )
})

it('drops a draft key and the device form on organization change', async () => {
  const { rerender } = render(<AddDeviceForm tenantId="east" open onClose={vi.fn()} />)
  await userEvent.click(button('A device by address'))
  fill('Username *', 'east-admin')
  await userEvent.click(button('New SSH key'))
  fill('Name', 'East')
  await userEvent.click(button('Paste private key'))
  fill('Private key', 'east-key')
  rerender(<AddDeviceForm tenantId="west" open onClose={vi.fn()} />)
  expect(screen.queryByLabelText('Private key')).toBeNull()
  expect(calls.create).not.toHaveBeenCalled()
  await userEvent.click(button('A device by address'))
  expect(field('Username *')).toHaveValue('')
  expect(field('SSH key')).toHaveValue('')
  await waitFor(() => expect(calls.list).toHaveBeenCalledWith('west', 'ssh_key'))
})

it('does not offer operators the administrator delete action', async () => {
  const user = useAuth.getState().user!
  useAuth.setState({ user: { ...user, role: 'operator' } })
  render(<CredentialProfilesPage tenantId="east" />)
  expect(await screen.findByText(key.ssh_public_key_fingerprint)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Delete Field backup' })).toBeNull()
})

it('explains the expected file format and catches a pasted public key', async () => {
  await newKey()
  expect(screen.getByRole('dialog')).toHaveTextContent('OpenSSH')
  await userEvent.click(button('Paste private key'))
  fill('Private key', 'ssh-ed25519 example-public-key')
  expect(await screen.findByRole('alert')).toHaveTextContent(/public key/i)
  expect(button('Create device credential')).toBeDisabled()
  fill('Private key', 'first line\nsecond line')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(button('Create device credential')).toBeEnabled()
})
