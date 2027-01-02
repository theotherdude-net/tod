import userEvent from '@testing-library/user-event'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@/test/test-utils'
import { AddDeviceForm } from '@/components/fleet/AddDeviceForm'

const createDevice = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    devicesApi: { ...actual.devicesApi, create: createDevice },
    vpnApi: { ...actual.vpnApi, getConfig: vi.fn().mockResolvedValue(null) },
    credentialProfilesApi: { ...actual.credentialProfilesApi, list: vi.fn().mockResolvedValue([{ id: 'printer', name: 'Printer', credential_type: 'snmp_v2c' }]) },
  }
})
vi.mock('@/components/ui/toast', () => ({ toast: vi.fn() }))

describe('RouterOS initial display name', () => {
  beforeEach(() => {
    createDevice.mockReset()
    createDevice.mockResolvedValue({ id: 'device-id', hostname: 'router-identity' })
  })

  it.each([
    ['', undefined],
    ['   ', undefined],
    ['operator-name', 'operator-name'],
  ])('submits %j without substituting the IP', async (name, expected) => {
    render(<AddDeviceForm tenantId="tenant-id" open start="address" onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('IP Address *'), { target: { value: '192.0.2.1' } })
    fireEvent.change(screen.getByLabelText('Display Name'), { target: { value: name } })
    fireEvent.change(screen.getByLabelText('API Connection'), { target: { value: 'auto' } })
    fireEvent.change(screen.getByLabelText('Username *'), { target: { value: 'test' } })
    fireEvent.change(screen.getByLabelText('Password *'), { target: { value: 'test' } })
    fireEvent.click(screen.getByRole('button', { name: /^Add Device$/ }))
    await waitFor(() => expect(createDevice).toHaveBeenCalledOnce())
    expect(createDevice).toHaveBeenCalledWith('tenant-id', expect.objectContaining({
      hostname: expected, ip_address: '192.0.2.1', tls_mode: 'auto',
    }))
  })
})

describe('RouterOS transport settings', () => {
  it.each(['auto', 'insecure', 'plain'])('submits %s mode and a custom SSH port', async (mode) => {
    createDevice.mockReset().mockResolvedValue({ id: 'device-id', hostname: 'test' })
    render(<AddDeviceForm tenantId="tenant-id" open start="address" onClose={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('IP Address *'), { target: { value: '192.0.2.1' } })
    fireEvent.change(screen.getByLabelText('Username *'), { target: { value: 'test' } })
    fireEvent.change(screen.getByLabelText('Password *'), { target: { value: 'test' } })
    fireEvent.change(screen.getByLabelText('SSH Port'), { target: { value: '65211' } })
    fireEvent.change(screen.getByLabelText('API Connection'), { target: { value: mode } })
    fireEvent.click(screen.getByRole('button', { name: /^Add Device$/ }))
    await waitFor(() => expect(createDevice).toHaveBeenCalledOnce())
    expect(createDevice).toHaveBeenCalledWith('tenant-id', expect.objectContaining({ ssh_port: 65211, tls_mode: mode }))
  })
})

it.each([['', '192.0.2.10'], [' Office printer ', 'Office printer']])('adds SNMP with optional name %j before polling', async (name, expected) => {
  createDevice.mockReset().mockResolvedValue({ hostname: expected })
  render(<AddDeviceForm tenantId="tenant-id" open start="address" onClose={vi.fn()} />)
  await userEvent.click(screen.getByRole('tab', { name: 'SNMP' }))
  fireEvent.change(await screen.findByLabelText('IP Address *'), { target: { value: '192.0.2.10' } })
  fireEvent.change(screen.getByLabelText('Display Name'), { target: { value: name } })
  // Radix scrolls the focused option into view, which jsdom does not implement.
  HTMLElement.prototype.scrollIntoView ??= vi.fn()
  screen.getByRole('combobox').focus()
  await userEvent.keyboard('{ArrowDown}')
  await screen.findByRole('option', { name: /Printer/ })
  await userEvent.keyboard('{Enter}')
  await userEvent.click(screen.getByRole('button', { name: 'Add Device' }))
  await waitFor(() => expect(createDevice).toHaveBeenCalledWith('tenant-id', expect.objectContaining({
    hostname: expected, ip_address: '192.0.2.10', credential_profile_id: 'printer', device_type: 'snmp',
  })))
})
