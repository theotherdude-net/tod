import { render, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { Route } from '../../routes/_authenticated/index'
import { tenantsApi } from '../../lib/api'

const navigate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({
  createFileRoute: () => (options: object) => ({ options, useSearch: () => ({}) }),
  useNavigate: () => navigate,
}))
vi.mock('../../lib/auth', () => ({ useAuth: () => ({}), isSuperAdmin: () => true }))
vi.mock('../fleet/Workspace', () => ({ FleetHome: () => <div>Overview</div> }))

it.each([true, false])('waits for the refreshed organization list before Setup (created %s)', async created => {
  navigate.mockClear()
  const client = new QueryClient()
  client.setQueryData(['tenants'], [])
  const list = vi.spyOn(tenantsApi, 'list').mockResolvedValue(created ? [{
    id: 'new', name: 'New', created_at: '', description: null, contact_email: null,
    user_count: 0, device_count: 0,
  }] : [])
  const Page = Route.options.component!
  render(<QueryClientProvider client={client}><Page /></QueryClientProvider>)
  await waitFor(() => expect(client.isFetching()).toBe(0))
  if (created) expect(navigate).not.toHaveBeenCalled()
  else await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/setup' }))
  list.mockRestore()
  client.clear()
})
