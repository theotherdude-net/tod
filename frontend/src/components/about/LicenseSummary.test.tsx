import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import userEvent from '@testing-library/user-event'
import { api } from '@/lib/api'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { LicenseStatus } from '@/lib/settingsApi'
import { LicenseSummary, OwnOrganizations } from './LicenseSummary'

const base: LicenseStatus = {
  tier: 'msp_starter', actual_devices: 300, licensed_devices: null, unlimited: true,
  licensee: 'Example', updates_until: '2026-12-21', release_date: '2026-12-21',
  msp_annual_usd: 499, customer_orgs: 10, max_customer_orgs: 10, key_invalid: false, over_limit: false,
  updates_expired: false, term_expired: false, over_org_limit: false,
}

describe('About license status', () => {
  it('shows signed terms without a warning on the boundary', () => {
    render(<LicenseSummary license={base} />)
    expect(screen.getByText('MSP Starter · Example')).toBeVisible()
    expect(screen.getByText(/10 \/ 10/)).toBeVisible()
    expect(screen.getByText(/Updates through · 2026-12-21/)).toBeVisible()
    expect(screen.queryByRole('alert')).toBeNull()
  })
  it.each<[Partial<LicenseStatus>, string]>([
    [{ tier: 'free', licensee: null, over_limit: true, licensed_devices: 250 }, 'limit of 250'],
    [{ key_invalid: true }, 'signature is invalid'],
    [{ customer_orgs: 11, over_org_limit: true }, 'exceed the limit of 10'],
    [{ customer_orgs: 1, max_customer_orgs: 0, over_org_limit: true }, 'mark its organization as Owned'],
    [{ updates_expired: true, updates_until: '2026-12-20' }, 'ended on 2026-12-20. This version was released on 2026-12-21'],
    [{ term_expired: true }, 'annual MSP term ended'],
  ])('explains %o', (changes, message) => {
    render(<LicenseSummary license={{ ...base, ...changes }} />)
    expect(screen.getByRole('alert')).not.toHaveClass('text-error')
    expect(screen.getByRole('alert')).toHaveTextContent(message)
  })
})

it('explains prices for additional customers and lapsed renewals', () => {
  const { rerender } = render(<LicenseSummary license={{ ...base, customer_orgs: 11, msp_annual_usd: 549, over_org_limit: true }} />)
  expect(screen.getByText(/\$549 per year/)).toBeVisible()
  rerender(<LicenseSummary license={{ ...base, tier: 'commercial' }} />)
  expect(screen.getByText(/\$149 a year/)).toBeVisible()
})

it('saves owned infrastructure and groups two customer sites without changing ownership', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'get').mockResolvedValue({ data: ['ISP', 'East', 'West'].map(name => ({ id: name, name, own: false, group: '' })) })
  const put = vi.spyOn(api, 'put').mockResolvedValue({ data: {} })
  try {
    render(<QueryClientProvider client={new QueryClient()}><OwnOrganizations /></QueryClientProvider>)
    expect(screen.getByRole('heading', { name: 'Ownership and customer groups' })).toBeVisible()
    await user.click(await screen.findByLabelText('Owned by you or affiliates: ISP'))
    expect(screen.queryByLabelText('Customer group for ISP')).toBeNull()
    for (const name of ['East', 'West']) {
      const filter = screen.getByLabelText('Find organization')
      await user.clear(filter)
      await user.type(filter, name)
      expect(screen.queryByText('ISP')).toBeNull()
      await user.click(screen.getByLabelText(`Assign group for ${name}`))
      await user.type(screen.getByLabelText(`Customer group for ${name}`), 'Acme')
    }
    await user.click(screen.getByText('Save ownership and groups'))
    expect(await screen.findByRole('status')).toHaveTextContent('Ownership and groups saved')
    expect(put).toHaveBeenCalledWith('/api/settings/license/organizations', {
      own: ['ISP'], groups: { East: 'Acme', West: 'Acme' },
    })
  } finally {
    vi.restoreAllMocks()
  }
})
