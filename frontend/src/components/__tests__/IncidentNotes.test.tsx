import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { IncidentNotes } from '../alerts/IncidentNotes'
import type { AlertEvent } from '@/lib/alertsApi'

const post = vi.hoisted(() => vi.fn().mockResolvedValue({}))
vi.mock('@/lib/api', () => ({
  api: { get: async () => ({ data: { items: [], more: false } }), post },
}))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { id: 'operator' } }),
  isOperator: () => true,
}))

async function openNotes(resolved: boolean) {
  const alert = {
    id: 'incident',
    tenant_id: 'org',
    device_id: 'router',
    resolved_at: resolved ? '2026-01-01T00:00:00Z' : null,
  } as AlertEvent
  render(
    <QueryClientProvider client={new QueryClient()}>
      <IncidentNotes alert={alert} />
    </QueryClientProvider>,
  )
  fireEvent.click(screen.getByText('Incident notes'))
  await screen.findByText('No team notes yet.')
  return screen.getByLabelText('Team note')
}

describe('Incident evidence visibility', () => {
  it('keeps active notes team-only and hides resolution controls', async () => {
    const field = await openNotes(false)
    expect(screen.queryByText('I verified this resolution')).toBeNull()
    fireEvent.change(field, { target: { value: 'Checking site' } })
    fireEvent.click(screen.getByText('Save team note'))
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/tenants/org/alerts/incident/notes', {
        body: 'Checking site',
        resolution: false,
        share_evidence: false,
      }),
    )
  })

  it('requires separate choices to attest and share, then resets both', async () => {
    const field = await openNotes(true)
    const verify = screen.getByLabelText('I verified this resolution') as HTMLInputElement
    const share = screen.getByLabelText(/Include in API evidence/) as HTMLInputElement
    fireEvent.click(verify)
    expect(share.checked).toBe(false)
    fireEvent.click(share)
    fireEvent.change(field, { target: { value: 'Replaced cable' } })
    fireEvent.click(screen.getByText('Save team note'))
    await waitFor(() => expect(share.checked).toBe(false))
    expect(verify.checked).toBe(false)
    expect(post).toHaveBeenCalledWith('/api/tenants/org/alerts/incident/notes', {
      body: 'Replaced cable',
      resolution: true,
      share_evidence: true,
    })
  })
})
