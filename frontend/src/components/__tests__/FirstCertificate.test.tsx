import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@/test/test-utils'
import { AddDeviceForm } from '@/components/fleet/AddDeviceForm'

const create = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    devicesApi: { ...actual.devicesApi, create },
    vpnApi: { ...actual.vpnApi, getConfig: vi.fn().mockResolvedValue(null) },
    credentialProfilesApi: {
      ...actual.credentialProfilesApi,
      list: vi.fn().mockResolvedValue([{ id: 'profile', name: 'Branch API', credential_type: 'routeros' }]),
    },
  }
})
vi.mock('@/components/ui/toast', () => ({ toast: vi.fn() }))

const tenant = 'test-organization'
const fingerprint = 'fe'.repeat(32)
const field = () => screen.getByLabelText(/SHA-256 certificate fingerprint/)
const mode = () => screen.getByLabelText('API Connection')
const change = (input: HTMLElement, value: string) => fireEvent.change(input, { target: { value } })
const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Add Device' }))

function form() {
  const view = render(<AddDeviceForm tenantId={tenant} open start="address" onClose={vi.fn()} />)
  change(screen.getByLabelText('IP Address *'), '192.0.2.1')
  change(screen.getByLabelText('Username *'), 'operator')
  change(screen.getByLabelText('Password *'), 'fixture')
  expect(mode()).toHaveValue('verify_first')
  expect(field()).toBeRequired()
  expect(field()).toHaveValue('')
  return view
}

beforeEach(() => {
  HTMLElement.prototype.scrollIntoView ??= vi.fn()
  create.mockReset().mockResolvedValue({ id: 'device', hostname: 'Branch' })
})

describe('Verify the router before the first login', () => {
  it('does not attempt a login when the default fingerprint is empty', () => {
    form()
    submit()
    expect(field()).toBeInvalid()
    expect(create).not.toHaveBeenCalled()
  })

  it('needs a fresh choice of automatic TLS when the form reopens', async () => {
    const view = form()
    change(mode(), 'auto')
    expect(mode()).toHaveValue('auto')
    expect(screen.queryByLabelText(/SHA-256 certificate fingerprint/)).toBeNull()
    expect(screen.getByText(/trusts the first key/i)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    view.rerender(<AddDeviceForm tenantId={tenant} open={false} start="address" onClose={vi.fn()} />)
    view.rerender(<AddDeviceForm tenantId={tenant} open start="address" onClose={vi.fn()} />)
    expect(mode()).toHaveValue('verify_first')
    expect(field()).toBeRequired()
    expect(field()).toHaveValue('')
    expect(screen.getByLabelText('Password *')).toHaveValue('')
    expect(create).not.toHaveBeenCalled()
  })

  it('forgets credentials and the connection choice if the parent closes the dialog', () => {
    const view = form()
    change(mode(), 'auto')
    view.rerender(<AddDeviceForm tenantId={tenant} open={false} start="address" onClose={vi.fn()} />)
    view.rerender(<AddDeviceForm tenantId={tenant} open start="address" onClose={vi.fn()} />)
    expect(mode()).toHaveValue('verify_first')
    expect(field()).toHaveValue('')
    expect(screen.getByLabelText('Password *')).toHaveValue('')
  })

  it('accepts the colon-separated certificate shown in a trusted session', async () => {
    form()
    expect(field()).toBeRequired()
    expect(field()).toHaveAccessibleDescription(/api-ssl.*System.*Certificates/)
    change(field(), '  ' + Array(32).fill('FE').join(':') + '  ')
    submit()
    await waitFor(() => expect(create).toHaveBeenCalledWith(tenant, expect.objectContaining({
      ip_address: '192.0.2.1', username: 'operator', tls_mode: 'verify_first',
      expected_certificate_sha256: fingerprint,
    })))
  })

  it('can use a stored polling credential without sending the manual one', async () => {
    form()
    await userEvent.click(screen.getByRole('button', { name: 'Use a device credential' }))
    screen.getByLabelText('Device credential *').focus()
    await userEvent.keyboard('{ArrowDown}')
    await screen.findByRole('option', { name: 'Branch API' })
    await userEvent.keyboard('{Enter}')
    change(field(), fingerprint)
    submit()
    await waitFor(() => expect(create).toHaveBeenCalledOnce())
    const body = create.mock.calls[0][1]
    expect(body).toMatchObject({
      credential_profile_id: 'profile', tls_mode: 'verify_first', expected_certificate_sha256: fingerprint,
    })
    expect(body).not.toHaveProperty('username')
    expect(body).not.toHaveProperty('password')
  })

  it.each(['ff'.repeat(31), 'ff:' + fingerprint.slice(2), 'zx'.repeat(32)])(
    'rejects a malformed fingerprint (%s) locally', (value) => {
      form()
      change(field(), value)
      submit()
      expect(screen.getByRole('alert')).toHaveTextContent('64 hexadecimal digits')
      expect(field()).toHaveFocus()
      expect(create).not.toHaveBeenCalled()
    },
  )

  it('clears the fingerprint when the target, mode or organization changes', async () => {
    const view = form()
    change(field(), fingerprint)
    change(screen.getByLabelText('IP Address *'), '192.0.2.2')
    expect(field()).toHaveValue('')
    change(field(), fingerprint)
    change(screen.getByLabelText('TLS API Port'), '9876')
    expect(field()).toHaveValue('')
    change(field(), fingerprint)
    change(mode(), 'auto')
    change(mode(), 'verify_first')
    expect(field()).toHaveValue('')
    change(field(), fingerprint)
    view.rerender(<AddDeviceForm tenantId="another" open start="address" onClose={vi.fn()} />)
    expect(mode()).toHaveValue('verify_first')
    expect(field()).toBeRequired()
    expect(field()).toHaveValue('')
  })

  it('does not send stale input when switching back to automatic TLS', async () => {
    form()
    change(field(), fingerprint)
    change(mode(), 'auto')
    submit()
    await waitFor(() => expect(create).toHaveBeenCalledOnce())
    expect(create.mock.calls[0][1]).not.toHaveProperty('expected_certificate_sha256')
  })

  it('shows the mismatch and keeps the chosen mode without retrying', async () => {
    create.mockRejectedValue({ response: { data: { detail: 'No login was sent.' } } })
    form()
    change(field(), fingerprint)
    submit()
    expect(await screen.findByRole('alert')).toHaveTextContent('No login was sent.')
    expect(mode()).toHaveValue('verify_first')
    expect(create).toHaveBeenCalledOnce()
  })

  it('handles an older API rejecting the new mode', async () => {
    create.mockRejectedValue({ response: { data: { detail: [{ loc: ['body','tls_mode'] }] } } })
    form()
    change(field(), fingerprint)
    submit()
    expect(await screen.findByRole('alert')).toHaveTextContent(/API and poller/)
    expect(create).toHaveBeenCalledOnce()
  })

  it('prevents a second submit or editing the comparison while connecting', async () => {
    create.mockImplementation(() => new Promise(() => {}))
    form()
    change(field(), fingerprint)
    submit()
    expect(await screen.findByRole('button', { name: 'Connecting...' })).toBeDisabled()
    expect(field()).toBeDisabled()
    expect(mode()).toBeDisabled()
    expect(create).toHaveBeenCalledOnce()
  })
})
