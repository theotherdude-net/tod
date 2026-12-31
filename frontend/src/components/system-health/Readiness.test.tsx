import { beforeEach, expect, it, vi } from 'vitest'
import userEvent from '@testing-library/user-event'
import { render, screen } from '@/test/test-utils'
import { Readiness } from './Readiness'

const get = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', () => ({ api: { get } }))
const report = {
  passed: false, email_enabled: true, checked_at: '2026-12-26T08:00:00Z', notices: ['Account setup needs HTTPS.'],
  checks: [{ name: 'Database', detail: 'Answers', ok: true, latency_ms: 3 }, { name: 'Disk', detail: 'Nearly full', ok: false }],
}
beforeEach(() => { get.mockReset() })

it('puts what needs a look first', async () => {
  get.mockResolvedValue({ data: report })
  render(<Readiness />)
  const rows = await screen.findAllByRole('listitem')
  expect(rows.map(r => r.textContent)).toEqual([expect.stringContaining('Disk'), expect.stringContaining('Database')])
  expect(screen.getByRole('note')).toHaveTextContent('Account setup needs HTTPS.')
})

it('keeps the last checks and gives the reason when they cannot be run again', async () => {
  get.mockResolvedValueOnce({ data: report }).mockRejectedValue(new Error('No answer from TOD'))
  render(<Readiness />)
  await screen.findByText('Disk')
  await userEvent.click(screen.getByRole('button', { name: 'Run checks' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('No answer from TOD')
  expect(screen.getByText('Disk')).toBeInTheDocument()
})
