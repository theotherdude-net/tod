import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { api } from '@/lib/api'
import { RemotePollerDialog } from './RemotePollerDialog'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function dialog() {
  vi.stubGlobal('isSecureContext', true)
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  vi.spyOn(api, 'post').mockResolvedValue({
    data: {
      id: '00000000-0000-4000-8000-000000000003',
      code: 'test-private-marker',
    },
  })
  const user = userEvent.setup()
  render(<RemotePollerDialog tenant="org" edit={{ kind: 'enroll' }} devices={[]} close={vi.fn()} />)
  return user
}

it('selects packages for the remote CPU before the ten-minute code starts', async () => {
  vi.stubGlobal('__POLLERS__', {
    'linux-arm64': { url: '/assets/pollers/test.run', sha256: 'c'.repeat(64) },
  })
  const user = dialog()
  const choice = screen.getByLabelText('Remote host')
  expect(choice).toHaveValue('linux-x64')
  expect(screen.queryByRole('link', { name: /installer/i })).toBeNull()
  await user.selectOptions(choice, 'linux-arm64')
  const download = screen.getByRole('link', {
    name: 'Download Linux ARM64 installer',
  })
  expect(download).toHaveAttribute('href', '/assets/pollers/test.run')
  expect(download).toHaveAttribute('download', 'TOD-Agent-V10-linux-arm64.run')
  expect(screen.getByText('c'.repeat(64))).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
  expect(screen.queryByText(/macOS/)).toBeNull()
})

it('uses Windows paths and the installer without publishing the code or new server fields', async () => {
  const user = dialog()
  await user.selectOptions(screen.getByLabelText('Remote host'), 'windows-x64')
  expect(screen.getByText(/Build from source/)).toBeVisible()
  expect(screen.queryByRole('link', { name: /installer/i })).toBeNull()
  await user.type(screen.getByLabelText('Site label'), 'Quarry')
  await user.click(screen.getByRole('button', { name: 'Generate pairing code' }))
  await screen.findByText('Pair the remote host')
  expect(vi.mocked(api.post).mock.calls[0][1]).toEqual({
    label: 'Quarry',
    interval: 60,
    checks: [],
    devices: [],
  })
  const field = screen.getByLabelText('TOD HTTPS address')
  await user.clear(field)
  await user.type(field, 'https://tod.example.org')
  const link = screen.getByRole('link', { name: 'Download agent.json' })
  const file = decodeURIComponent(link.getAttribute('href')!.split(',')[1])
  expect(file).not.toContain('test-private-marker')
  expect(JSON.parse(file)).toMatchObject({
    state_dir: '%LOCALAPPDATA%\\TOD-Agent',
    token_file: '%LOCALAPPDATA%\\TOD-Agent\\00000000-0000-4000-8000-000000000003.token',
    checks: {},
    snmp: {},
  })
  expect(screen.getByText('Install and pair')).toBeVisible()
  expect(screen.queryByText(/sudo sh/)).toBeNull()
})

it('explains the short Linux installer path without starting enrollment on selection', async () => {
  const user = dialog()
  await user.selectOptions(screen.getByLabelText('Remote host'), 'linux-arm64')
  expect(api.post).not.toHaveBeenCalled()
  await user.type(screen.getByLabelText('Site label'), 'Quarry')
  await user.click(screen.getByRole('button', { name: 'Generate pairing code' }))
  expect(
    await screen.findByText('sudo sh ./TOD-Agent-V10-linux-arm64.run ./agent.json'),
  ).toBeVisible()
  expect(screen.getByText(/manual pairing/i)).toBeInTheDocument()
})
