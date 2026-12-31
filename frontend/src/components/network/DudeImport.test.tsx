import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/lib/api'
import { prepareDudeFile } from '@/lib/dudeFile'
import { isTenantAdmin } from '@/lib/auth'
import sample from '@/test/fixtures/dude-layout.json'
import { DudeMaps } from './DudeMaps'
import { DudeReview } from '@/components/fleet/DudeReview'

const layout = { ...sample, format: 'tod-dude-v2' as const }

vi.mock('@/lib/dudeFile', () => ({ prepareDudeFile: vi.fn() }))
vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: {} }), isTenantAdmin: vi.fn(() => true) }))
vi.mock('@/lib/api', () => ({
  api: {
    get: vi.fn(async (url: string) => ({ data: url.endsWith('/bindings') ? [] : null })),
    post: vi.fn(),
    put: vi.fn(),
  },
  metricsApi: { fleetSummary: async () => [] },
  devicesApi: { list: async () => ({ total: 0, items: [] }) },
}))
vi.mock('@/lib/settingsApi', () => ({ getLicenseStatus: async () => null }))
const mount = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DudeMaps tenant={layout.tenant} />
    </QueryClientProvider>,
  )
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(isTenantAdmin).mockReturnValue(true)
})
function choose() {
  fireEvent.change(screen.getByLabelText('Open Dude export'), {
    target: { files: [new File(['private'], 'backup')] },
  })
}
it('keeps the archive local until a separate map preview and explicit save', async () => {
  vi.mocked(prepareDudeFile).mockResolvedValue(layout)
  vi.mocked(api.post).mockResolvedValue({ data: layout })
  vi.mocked(api.put).mockResolvedValue({ data: layout })
  mount()
  choose()
  const preview = await screen.findByRole('button', { name: 'Preview maps' })
  expect(api.post).not.toHaveBeenCalled()
  expect(api.put).not.toHaveBeenCalled()
  fireEvent.click(preview)
  const save = await screen.findByRole('button', { name: 'Save import' })
  expect(api.post).toHaveBeenCalledWith('/api/tenants/' + layout.tenant + '/dude/preview', layout)
  expect(api.put).not.toHaveBeenCalled()
  await waitFor(() => expect(save).toBeEnabled())
  fireEvent.click(save)
  await waitFor(() =>
    expect(api.put).toHaveBeenCalledWith('/api/tenants/' + layout.tenant + '/dude', layout),
  )
})
it('discards a local file without sending a preview', async () => {
  vi.mocked(prepareDudeFile).mockResolvedValue(layout)
  mount()
  choose()
  fireEvent.click(await screen.findByRole('button', { name: 'Discard file' }))
  expect(screen.queryByRole('button', { name: 'Preview maps' })).toBeNull()
  expect(api.post).not.toHaveBeenCalled()
})
it('keeps the administrator requirement on both inputs', () => {
  vi.mocked(isTenantAdmin).mockReturnValue(false)
  mount()
  expect(screen.queryByLabelText('Open Dude export')).toBeNull()
  expect(screen.queryByLabelText('Preview converted Dude JSON')).toBeNull()
})
it('refuses a file prepared for another organization', async () => {
  vi.mocked(prepareDudeFile).mockResolvedValue({ ...layout, tenant: 'other' })
  mount()
  choose()
  await screen.findByText(/different organization/)
  expect(api.post).not.toHaveBeenCalled()
  expect(api.put).not.toHaveBeenCalled()
})
it('keeps the original JSON preview working', async () => {
  vi.mocked(api.post).mockResolvedValue({ data: layout })
  mount()
  fireEvent.change(screen.getByLabelText('Preview converted Dude JSON'), {
    target: { files: [{ size: 1000, text: async () => JSON.stringify(layout) }] },
  })
  await screen.findByRole('button', { name: 'Save import' })
  expect(prepareDudeFile).not.toHaveBeenCalled()
  expect(api.put).not.toHaveBeenCalled()
})

it('offers the same export for separate device enrollment without selecting any rows', async () => {
  const row = { hostname: 'Office', ip_address: '192.0.2.9' }
  vi.mocked(prepareDudeFile).mockResolvedValue({
    format: 'tod-dude-v1',
    tenant: layout.tenant,
    devices: [row],
  })
  const select = vi.fn()
  render(<DudeReview tenant={layout.tenant} disabled={false} onSelect={select} />)
  choose()
  const office = await screen.findByText('Office')
  expect(office.closest('label')?.querySelector('input')).not.toBeChecked()
  expect(select).toHaveBeenLastCalledWith([])
  expect(api.post).not.toHaveBeenCalled()
  expect(api.put).not.toHaveBeenCalled()
  fireEvent.click(office)
  expect(select).toHaveBeenLastCalledWith([row])
})
