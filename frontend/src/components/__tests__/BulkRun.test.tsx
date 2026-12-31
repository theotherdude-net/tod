import { describe, it, expect, vi } from 'vitest'
import { render, screen, waitFor } from '@/test/test-utils'
import userEvent from '@testing-library/user-event'
import { api } from '@/lib/api'
import { RunReport, GatewayImpact } from '../operations/BulkRun'

vi.mock('@/lib/api', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api')>('@/lib/api')),
  api: { get: vi.fn(), post: vi.fn() },
}))

describe('Bulk run review', () => {
  it('limits resume to confirmed, unattempted devices and exposes the recorded impact', async () => {
    vi.mocked(api.get).mockResolvedValue({
      data: {
        id: 'test',
        state: 'paused',
        plan: { path: '/ip/dns', properties: { servers: 'new' } },
        impact: [{ id: 'a', name: 'gateway', count: 1, affected: [{ id: 'b', name: 'branch' }] }],
        steps: [
          { id: 'a', name: 'gateway', state: 'unknown' },
          { id: 'b', name: 'branch', state: 'pending', evidence: { before: { servers: 'old' } } },
        ],
      },
    })
    vi.mocked(api.post).mockResolvedValue({ data: {} })
    const user = userEvent.setup()
    render(<RunReport tenant="org" id="test" />)
    await screen.findByText(/1 unknown/)
    expect(screen.getByText(/old → new/)).toBeInTheDocument()
    await user.click(screen.getByText(/1 downstream/))
    expect(screen.getByText(/branch · also selected/)).toBeVisible()
    const confirm = screen.getByRole('button', { name: 'Resume on 1' })
    expect(confirm).toBeDisabled()
    await user.type(screen.getByRole('textbox'), '1')
    await user.click(confirm)
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/tenants/org/bulk/test/resume', null, {
        params: { count: 1 },
      }),
    )
  })
  it('distinguishes incomplete dependencies from no recorded children', () => {
    const { rerender } = render(<GatewayImpact ids={[]} failed />)
    expect(screen.getByRole('alert')).toHaveTextContent('failed')
    rerender(<GatewayImpact ids={[]} impact={[]} />)
    expect(screen.getByText(/Unmapped paths/)).toBeVisible()
  })
})
