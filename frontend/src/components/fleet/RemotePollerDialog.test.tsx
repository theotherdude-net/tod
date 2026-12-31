import { afterEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { api } from '@/lib/api'
import { RemotePollerDialog, type Agent } from './RemotePollerDialog'

const id = '00000000-0000-4000-8000-000000000003'
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function open(state = 'Pending') {
  vi.stubGlobal('isSecureContext', true)
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  vi.spyOn(api, 'post').mockResolvedValue({ data: { id, code: 'synthetic-pairing-fixture' } })
  const user = userEvent.setup()
  const agent: Agent = {
    id,
    state,
    label: 'Quarry',
    interval_seconds: 60,
    targets: {},
    checks: [],
    last_seen: null,
    queued: 0,
    dropped: 0,
    invalid: 0,
    agent_version: null,
    results: [],
  }
  render(
    <RemotePollerDialog
      agents={[agent]}
      tenant="org"
      edit={{ kind: 'enroll' }}
      devices={[]}
      close={vi.fn()}
    />,
  )
  await user.type(screen.getByLabelText('Site label'), 'Quarry')
  await user.click(screen.getByRole('button', { name: 'Generate pairing code' }))
  await screen.findByText('Pair the remote host')
  return user
}

it('downloads a scoped template without the pairing code or host permissions', async () => {
  const user = await open()
  const origin = screen.getByLabelText('TOD HTTPS address')
  await user.clear(origin)
  await user.type(origin, 'https://tod.example.org:8443/')
  const link = screen.getByRole('link', { name: 'Download agent.json' })
  expect(link).toHaveAttribute('download', 'agent.json')
  const text = decodeURIComponent(link.getAttribute('href')!.split(',')[1])
  expect(text).not.toContain('synthetic-pairing-fixture')
  expect(JSON.parse(text)).toEqual({
    managed: true,
    id,
    origin: 'https://tod.example.org:8443',
    state_dir: '/var/lib/tod-agent',
    token_file: '/var/lib/tod-agent/' + id + '.token',
    snmp: {},
    checks: {},
  })
  expect(screen.getByText('tod-agent agent.json --once')).toBeInTheDocument()
  for (const bad of [
    'http://tod.example.org',
    'https://tod.example.org/other',
    'https://tod.example.org?site=1',
    'https://operator@tod.example.org',
    'https://tod.example.org#fragment',
  ]) {
    await user.clear(origin)
    await user.type(origin, bad)
    expect(screen.queryByRole('link', { name: 'Download agent.json' })).toBeNull()
  }
})

it.each(['Expired', 'Revoked'])(
  'hides the template and code for a %s enrollment',
  async (state) => {
    await open(state)
    expect(screen.queryByText('synthetic-pairing-fixture')).toBeNull()
    expect(screen.queryByLabelText('TOD HTTPS address')).toBeNull()
    expect(screen.queryByText('tod-agent agent.json --pair')).toBeNull()
  },
)
it('points an already paired site to its first test without showing the code', async () => {
  await open('Connected')
  expect(screen.queryByText('synthetic-pairing-fixture')).toBeNull()
  expect(screen.getByText('tod-agent agent.json --once')).toBeInTheDocument()
  expect(screen.queryByText('tod-agent agent.json --pair')).toBeNull()
})
