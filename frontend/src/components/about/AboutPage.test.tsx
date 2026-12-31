import { beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen, waitFor } from '@/test/test-utils'
import { AboutPage } from './AboutPage'

const at = vi.hoisted(() => ({ root: true, confirm: vi.fn() }))
const calls = vi.hoisted(() => ({ getLicenseStatus: vi.fn(), activateLicense: vi.fn(), removeLicense: vi.fn(), licenseOrganizations: vi.fn(), saveOwnOrganizations: vi.fn() }))
vi.mock('@/lib/settingsApi', () => calls)
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: {} }), isSuperAdmin: () => at.root }))
vi.mock('@/components/ui/confirm-action', () => ({ confirmAction: at.confirm }))
const license = {
  tier: 'commercial', actual_devices: 300, licensed_devices: null, unlimited: true, licensee: 'Example', updates_until: '2027-12-21', release_date: '2026-12-21',
  msp_annual_usd: null, customer_orgs: 0, max_customer_orgs: 0, key_invalid: false, over_limit: false, updates_expired: false, term_expired: false, over_org_limit: false,
}
beforeEach(() => {
  vi.clearAllMocks()
  at.root = true
  calls.getLicenseStatus.mockResolvedValue(license)
  calls.licenseOrganizations.mockResolvedValue([])
})

it('says so when the license did not load, and still shows the version', async () => {
  calls.getLicenseStatus.mockRejectedValue(new Error('The database is restarting'))
  render(<AboutPage />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The database is restarting')
  expect(screen.getByRole('button', { name: /ANSI artwork/ })).toBeVisible()
})

it('asks before it removes a license key', async () => {
  at.confirm.mockResolvedValueOnce(false).mockResolvedValue(true)
  render(<AboutPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'Remove license key' }))
  expect(at.confirm).toHaveBeenCalled()
  expect(calls.removeLicense).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Remove license key' }))
  await waitFor(() => expect(calls.removeLicense).toHaveBeenCalledOnce())
})

it('gives the reason a key was refused and keeps what was typed', async () => {
  calls.activateLicense.mockRejectedValue(new Error('This key is for another product.'))
  render(<AboutPage />)
  const field = await screen.findByLabelText('Replace license key')
  await userEvent.type(field, 'TOD1-x')
  await userEvent.click(screen.getByRole('button', { name: 'Activate' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('another product')
  expect(field).toHaveValue('TOD1-x')
})

it('shows other people the terms and no controls', async () => {
  at.root = false
  render(<AboutPage />)
  expect(await screen.findByText(/300/)).toBeVisible()
  expect(screen.queryByLabelText(/license key/)).toBeNull()
  expect(calls.licenseOrganizations).not.toHaveBeenCalled()
})
