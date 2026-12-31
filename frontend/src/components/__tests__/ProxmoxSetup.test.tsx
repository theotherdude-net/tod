import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { api } from '@/lib/api'
import { ProxmoxSetup } from '../fleet/ProxmoxSetup'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('requires a secure context for tokens', async () => {
  vi.stubGlobal('isSecureContext', false)
  render(<ProxmoxSetup base="/test" />)
  await userEvent.click(screen.getByText('Connect Proxmox VE'))
  expect(screen.queryByLabelText('API token')).toBeNull()
  expect(screen.getByText(/HTTPS or localhost/)).toBeInTheDocument()
})

it('previews then saves and enrolls only the chosen guest', async () => {
  vi.stubGlobal('isSecureContext', true)
  const post = vi
    .spyOn(api, 'post')
    .mockResolvedValueOnce({
      data: { resources: [{ name: 'db', resource_id: 'lxc/1', source_state: 'running' }] },
    })
    .mockResolvedValueOnce({ data: { id: 'site' } })
    .mockResolvedValueOnce({
      data: [
        {
          id: 'one',
          name: 'db',
          resource: 'lxc/1',
          state: 'running',
          guest: true,
          linked: false,
          alerts: false,
        },
        {
          id: 'two',
          name: 'host',
          resource: 'node/pve',
          guest: false,
          linked: false,
          alerts: false,
        },
      ],
    })
    .mockResolvedValueOnce({ data: { added: 1 } })
  const u = userEvent.setup()
  render(<ProxmoxSetup base="/test" />)
  await u.click(screen.getByText('Connect Proxmox VE'))
  await u.type(screen.getByLabelText('Cluster name'), 'PVE')
  await u.type(screen.getByLabelText('HTTPS origin'), 'https://pve.test')
  await u.type(screen.getByLabelText('API token'), 'user@pve!tod=value')
  await u.click(screen.getByText('Test connection'))
  expect(post.mock.calls[0][1]).toMatchObject({ save: false })
  await u.click(await screen.findByText('Connect and choose devices'))
  expect(post.mock.calls[1][1]).toMatchObject({ save: true })
  expect(await screen.findByLabelText('Alert if db stops')).toBeDisabled()
  await u.click(screen.getByLabelText(/db · lxc/))
  await u.click(screen.getByLabelText('Alert if db stops'))
  await u.click(screen.getByText('Save fleet'))
  expect(post).toHaveBeenLastCalledWith('/test/integrations/proxmox/site/fleet', {
    selected: ['one'],
    alerts: ['one'],
  })
  expect(await screen.findByText(/Fleet saved/)).toBeInTheDocument()
})
