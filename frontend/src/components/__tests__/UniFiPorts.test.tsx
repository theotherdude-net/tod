import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { UniFiPorts } from '@/components/fleet/UniFiPorts'
import { api } from '@/lib/api'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('leaves file configuration alone', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({
    data: [{ source_id: 'abc', name: 'Gateway', enabled: true, ip_address: '192.168.1.1' }],
  })
  render(<UniFiPorts base="/file" managed={false} finish={vi.fn()} />)
  expect(await screen.findByText(/Managed on the server/)).toBeInTheDocument()
  expect(screen.queryByText('Disable SNMP')).toBeNull()
})

it('submits the LAN address and community only after opting in', async () => {
  vi.stubGlobal('isSecureContext', true)
  const router = { source_id: 'abc', name: 'Gateway', enabled: false }
  vi.spyOn(api, 'get')
    .mockResolvedValueOnce({ data: [router] })
    .mockResolvedValue({ data: [{ ...router, enabled: true, ip_address: '192.168.1.1' }] })
  const post = vi
    .spyOn(api, 'post')
    .mockResolvedValueOnce({
      data: [
        {
          index: 9,
          name: 'ge-0/0/1',
          selected: true,
          selectable: true,
          unique: true,
          kind: 'Ethernet',
          status: 1,
          bits: 64,
        },
        {
          index: 12,
          name: 'wlan0',
          selected: false,
          selectable: true,
          unique: true,
          kind: 'Wireless',
          status: 1,
          bits: 64,
        },
      ],
    })
    .mockResolvedValue({ data: { id: 'ok' } })
  render(<UniFiPorts base="/site" managed finish={vi.fn()} />)
  await userEvent.type(await screen.findByLabelText('Device LAN address'), '192.168.1.1')
  await userEvent.type(screen.getByLabelText('Read-only community'), 'fixture')
  expect(post).not.toHaveBeenCalled()
  expect(screen.getByText('Enable SNMP')).toBeDisabled()
  await userEvent.click(screen.getByText('Discover interfaces'))
  await userEvent.type(await screen.findByLabelText('Label for ge-0/0/1'), 'WAN')
  expect(screen.queryByLabelText('Label for wlan0')).toBeNull()
  await userEvent.click(screen.getByText('Enable SNMP'))
  expect(post.mock.calls[1].slice(0, 2)).toEqual([
    '/site/ports',
    {
      source_id: 'abc',
      address: '192.168.1.1',
      community: 'fixture',
      interfaces: { 'ge-0/0/1': 'WAN' },
    },
  ])
  expect(await screen.findByText('Disable SNMP')).toBeInTheDocument()
  expect(screen.queryByLabelText('Read-only community')).toBeNull()
})

it('updates selected interfaces and keeps labels without resending credentials', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({
    data: [{ source_id: 'a', name: 'AP', enabled: true, count: 1 }],
  })
  vi.spyOn(api, 'post').mockResolvedValue({
    data: [
      {
        name: 'wlan0',
        index: 1,
        kind: 'Wireless',
        label: 'Radio',
        selected: true,
        selectable: true,
        unique: true,
        bits: 64,
        status: 1,
      },
    ],
  })
  const put = vi.spyOn(api, 'put').mockResolvedValue({ data: {} })
  render(<UniFiPorts base="/saved" managed finish={vi.fn()} />)
  await userEvent.click(await screen.findByText('Discover interfaces'))
  await userEvent.type(await screen.findByLabelText('Label for wlan0'), ' 1')
  await userEvent.click(screen.getByText('Save interfaces'))
  expect(put.mock.calls[0].slice(0, 2)).toEqual([
    '/saved/ports/a',
    { interfaces: { wlan0: 'Radio 1' } },
  ])
})
