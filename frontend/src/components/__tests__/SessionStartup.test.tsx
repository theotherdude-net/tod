import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import App from '../../App'
import { useAuth } from '../../lib/auth'
import { authApi } from '../../lib/api'

vi.mock('../../routeTree.gen', () => ({ routeTree: {} }))
vi.mock('@tanstack/react-router', () => ({
  createRouter: () => ({}),
  RouterProvider: () => <div>Router ready</div>,
}))

it('holds routing until a failed startup check can be retried', async () => {
  const me = vi.spyOn(authApi, 'me')
    .mockRejectedValueOnce(new Error('temporarily unavailable'))
    .mockResolvedValueOnce({
      id: 'fixture', email: 'test@example.com', name: 'Test',
      tenant_id: null, role: 'viewer', auth_version: 1,
    })
  render(<App />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not verify your session')
  expect(screen.queryByText('Router ready')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('Router ready')).toBeTruthy()
  expect(useAuth.getState().isAuthenticated).toBe(true)
  expect(me).toHaveBeenCalledTimes(2)
  me.mockRestore()
  useAuth.setState(useAuth.getInitialState())
})
