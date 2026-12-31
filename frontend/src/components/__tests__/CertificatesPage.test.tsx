import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, type AxiosResponse } from 'axios'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor, within } from '@/test/test-utils'
import { checkWarning } from '@/test/warningDialog'
import { CertificatesPage } from '../certificates/CertificatesPage'

const at = vi.hoisted(() => ({ role: 'tenant_admin' }))
const calls = vi.hoisted(() => ({
  getCA: vi.fn(), createCA: vi.fn(), getDeviceCerts: vi.fn(), signCert: vi.fn(), deployCert: vi.fn(), bulkDeploy: vi.fn(),
  rotateCert: vi.fn(), revokeCert: vi.fn(), getCACertPEM: vi.fn(), routers: vi.fn(),
}))
vi.mock('@/lib/certificatesApi', () => ({ certificatesApi: calls }))
vi.mock('@/lib/routerTargets', () => ({ routerTargets: calls.routers }))
vi.mock('@/lib/auth', async () => ({
  ...(await vi.importActual<typeof import('@/lib/auth')>('@/lib/auth')),
  useAuth: () => ({ user: { id: 'u', role: at.role, tenant_id: 'org' } }),
}))
vi.mock('@/components/ui/device-link', () => ({ DeviceLink: ({ children }: { children: React.ReactNode }) => <span>{children}</span> }))

const DAY = 864e5
const day = (n: number) => new Date(Date.now() + n * DAY).toISOString()
const cert = (id: string, device: string, status: string, days = 400, more = {}) => ({
  id, tenant_id: 'org', device_id: device, ca_id: 'ca', common_name: 'router-' + device, fingerprint_sha256: 'AB:CD', serial_number: '1',
  not_valid_before: day(-10), not_valid_after: day(days), status, deployed_at: day(-5), created_at: day(-10), updated_at: day(-5), ...more,
})
const row = async (name: string) => (await screen.findByText(name)).closest('li')!

beforeEach(() => {
  vi.clearAllMocks()
  at.role = 'tenant_admin'
  calls.getCA.mockResolvedValue({ id: 'ca', common_name: 'Portal Root CA', fingerprint_sha256: 'AA:BB', serial_number: '9', not_valid_before: day(-9), not_valid_after: day(3000), created_at: day(-9), tenant_id: 'org' })
  calls.getDeviceCerts.mockResolvedValue([])
  calls.routers.mockResolvedValue(['a', 'b', 'c'].map(id => ({ id, hostname: 'router-' + id, ip_address: '192.0.2.1', model: null, status: 'online' })))
})

describe('Certificates', () => {
  it('tells an expired certificate from a working one, and offers to renew it', async () => {
    calls.getDeviceCerts.mockResolvedValue([cert('1', 'a', 'deployed'), cert('2', 'b', 'deployed', 12), cert('3', 'c', 'deployed', -3)])
    calls.rotateCert.mockResolvedValue({ success: true, device_id: 'c' })
    const user = userEvent.setup()
    render(<CertificatesPage />)
    expect(await row('router-a')).toHaveTextContent('Installed')
    expect(await row('router-b')).toHaveTextContent('Expires in 12 days')
    const expired = await row('router-c')
    expect(expired).toHaveTextContent('Expired')
    await user.click(within(expired).getByRole('button', { name: 'Renew router-c' }))
    await user.click(await screen.findByRole('button', { name: 'Renew certificate' }))
    expect(calls.rotateCert).toHaveBeenCalledWith('3', 'org')
  })

  it.each([
    ['Renew', 'TOD signs a new certificate and installs it on the router. The old one is retired.'],
    ['Revoke', 'This can’t be undone. TOD stops verifying this router’s identity until you install a new certificate.'],
  ])('announces the warning for %s and lets the administrator leave without a change', async (action, message) => {
    calls.getDeviceCerts.mockResolvedValue([cert('1', 'a', 'deployed')])
    render(<CertificatesPage />)
    const opener = within(await row('router-a')).getByRole('button', { name: `${action} router-a` })
    await checkWarning(opener, `${action} the certificate of router-a?`, message)
    expect(calls.rotateCert).not.toHaveBeenCalled()
    expect(calls.revokeCert).not.toHaveBeenCalled()
  })

  it('shows each router once, by the certificate it uses', async () => {
    calls.getDeviceCerts.mockResolvedValue([cert('2', 'a', 'issued'), cert('1', 'a', 'deployed'), cert('0', 'a', 'revoked')])
    render(<CertificatesPage />)
    expect(await row('router-a')).toHaveTextContent('Installed')
    expect(screen.getAllByText('router-a')).toHaveLength(1)
  })

  it('gives an operator nothing the server would refuse', async () => {
    at.role = 'operator'
    calls.getDeviceCerts.mockResolvedValue([cert('1', 'a', 'deployed'), cert('2', 'b', 'issued')])
    render(<CertificatesPage />)
    await row('router-a')
    for (const name of [/renew/i, /revoke/i, /install/i]) expect(screen.queryByRole('button', { name })).toBeNull()
  })

  it('does not offer to start over when the authority did not load', async () => {
    calls.getCA.mockRejectedValue(new AxiosError('Request failed with status code 500', undefined, undefined, undefined,
      { status: 500, data: {} } as AxiosResponse))
    render(<CertificatesPage />)
    expect(await screen.findByRole('alert')).toBeVisible()
    expect(screen.queryByRole('button', { name: /create/i })).toBeNull()
  })

  it('offers every router without a working certificate, and names the one that failed', async () => {
    calls.getDeviceCerts.mockResolvedValue([cert('1', 'a', 'deployed'), cert('9', 'c', 'deployed', -3)])
    calls.bulkDeploy.mockResolvedValue([{ success: true, device_id: 'b' }, { success: false, device_id: 'c', error: 'SFTP is off on this router' }])
    const user = userEvent.setup()
    render(<CertificatesPage />)
    await user.click(await screen.findByRole('button', { name: 'Install certificates…' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(await within(dialog).findByRole('checkbox', { name: 'Select all 2' }))
    await user.click(within(dialog).getByRole('button', { name: 'Install on 2 routers' }))
    await waitFor(() => expect(calls.bulkDeploy).toHaveBeenCalledWith(['b', 'c'], 'org'))
    const failed = await within(dialog).findByText(/SFTP is off/)
    expect(failed.closest('li')).toHaveTextContent('router-c')
    expect(dialog).toHaveTextContent('Installed on 1 router')
  })

  it('installs a waiting certificate instead of signing a second one', async () => {
    calls.getDeviceCerts.mockResolvedValue([cert('7', 'b', 'issued')])
    calls.deployCert.mockResolvedValue({ success: true, device_id: 'b' })
    const user = userEvent.setup()
    render(<CertificatesPage />)
    await user.click(await screen.findByRole('button', { name: 'Install certificates…' }))
    await user.click(await screen.findByRole('checkbox', { name: /router-b/ }))
    await user.click(screen.getByRole('button', { name: 'Install on 1 router' }))
    await waitFor(() => expect(calls.deployCert).toHaveBeenCalledWith('7', 'org'))
    expect(calls.signCert).not.toHaveBeenCalled()
  })

  it('asks for the name before it revokes', async () => {
    calls.getDeviceCerts.mockResolvedValue([cert('1', 'a', 'deployed')])
    calls.revokeCert.mockResolvedValue({})
    const user = userEvent.setup()
    render(<CertificatesPage />)
    await user.click(within(await row('router-a')).getByRole('button', { name: 'Revoke router-a' }))
    const go = await screen.findByRole('button', { name: 'Revoke certificate' })
    expect(go).toBeDisabled()
    await user.type(screen.getByLabelText('Type router-a to confirm'), 'router-a')
    await user.click(go)
    expect(calls.revokeCert).toHaveBeenCalledWith('1', 'org')
  })
})
