import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { UniFiSetup } from '@/components/fleet/UniFiSetup'
import { api } from '@/lib/api'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('requires a secure browser context for the key', async () => {
  vi.stubGlobal('isSecureContext', false)
  render(<UniFiSetup base="/test" done={vi.fn()} />)
  await userEvent.click(screen.getByText('Connect UniFi'))
  expect(screen.queryByLabelText('Site Manager API key')).toBeNull()
})

it('checks the key before saving a chosen site and clears it on success', async () => {
  vi.stubGlobal('isSecureContext', true)
  const done = vi.fn()
  const post = vi
    .spyOn(api, 'post')
    .mockResolvedValueOnce({
      data: {
        sites: [
          { id: 'a', name: 'North' },
          { id: 'b', name: 'South' },
        ],
      },
    })
    .mockResolvedValueOnce({ data: { id: 'saved' } })
  render(<UniFiSetup base="/test" done={done} />)
  await userEvent.click(screen.getByText('Connect UniFi'))
  await userEvent.type(screen.getByLabelText('Console ID'), 'console')
  await userEvent.type(screen.getByLabelText('Site Manager API key'), 'test-key')
  await userEvent.click(screen.getByText('Test and list sites'))
  expect(post.mock.calls[0][1]).toMatchObject({ site_id: null })
  await userEvent.selectOptions(screen.getByRole('combobox'), 'b')
  await userEvent.click(screen.getByText('Connect site'))
  expect(post.mock.calls[1][1]).toMatchObject({ site_id: 'b' })
  expect(done).toHaveBeenCalledWith('saved')
  await userEvent.click(screen.getByText('Connect UniFi'))
  expect(screen.getByLabelText('Site Manager API key')).toHaveValue('')
})

it('tests a local switch before replacing credentials and retains the original site', async () => {
  vi.stubGlobal('isSecureContext', true)
  const done = vi.fn()
  const post = vi
    .spyOn(api, 'post')
    .mockResolvedValueOnce({
      data: { sites: [{ id: 'same', name: 'North' }], linked: ['AP1', 'AP2'] },
    })
    .mockResolvedValueOnce({ data: { id: 'original' } })
  render(<UniFiSetup base="/test" existing={{ id: 'original', label: 'North' }} done={done} />)
  await userEvent.click(screen.getByText('Change connection'))
  await userEvent.type(screen.getByLabelText('Site Manager API key'), 'cloud-only')
  await userEvent.click(screen.getByLabelText('Local Network'))
  expect(screen.getByLabelText('Local Network API key')).toHaveValue('')
  await userEvent.type(screen.getByLabelText('Controller LAN IPv4 address'), '192.168.1.1')
  await userEvent.type(screen.getByLabelText(/Certificate hostname/), 'console.test')
  await userEvent.type(screen.getByLabelText('Local Network API key'), 'local-only')
  await userEvent.click(screen.getByText('Test and list sites'))
  expect(await screen.findByText('AP1, AP2')).toBeInTheDocument()
  expect(done).not.toHaveBeenCalled()
  expect(post.mock.calls[0][1]).toEqual({
    site_id: null,
    replace_id: 'original',
    local_ip: '192.168.1.1',
    tls_name: 'console.test',
    api_key: 'local-only',
    ca_pem: '',
  })
  await userEvent.click(screen.getByText('Save connection'))
  expect(post.mock.calls[1][1]).toMatchObject({ site_id: 'same', replace_id: 'original' })
  expect(done).toHaveBeenCalledWith('original')
})
