import { expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ApiKeysPage } from '../settings/ApiKeysPage'
import { apiKeysApi } from '@/lib/api'

vi.mock('@/lib/api', () => ({
  apiKeysApi: {
    list: async () => [],
    create: vi.fn(async () => {
      throw Error()
    }),
  },
  sitesApi: { list: async () => ({ sites: [{ id: 'west', name: 'Office' }] }) },
}))

it('requires a site and expiry and clears broader scopes for MSP grants', async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ApiKeysPage tenantId="org" />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getAllByText('Create TOD API key')[0])
  fireEvent.change(screen.getByPlaceholderText(/Reporting script/), {
    target: { value: 'Support' },
  })
  fireEvent.click(screen.getByText('Devices: Write'))
  fireEvent.click(screen.getByLabelText(/Grant MSP/))
  const submit = screen.getByText('Create Key')
  expect(submit).toBeDisabled()
  await screen.findByText('Office')
  fireEvent.change(screen.getByLabelText('MSP site'), { target: { value: 'west' } })
  expect(submit).toBeDisabled()
  fireEvent.change(document.querySelector('input[type=date]')!, { target: { value: '2099-01-02' } })
  fireEvent.click(submit)
  await waitFor(() =>
    expect(apiKeysApi.create).toHaveBeenCalledWith('org', {
      name: 'Support',
      scopes: ['msp:evidence'],
      msp_site_id: 'west',
      expires_at: '2099-01-02T00:00:00.000Z',
    }),
  )
  expect(await screen.findByRole('alert')).toBeInTheDocument()
})
