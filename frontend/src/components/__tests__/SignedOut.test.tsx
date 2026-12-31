import { cleanup, render } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import { Route } from '@/routes/_authenticated'

const { navigation, auth } = vi.hoisted(() => ({
  navigation: vi.fn(),
  auth: { isAuthenticated: false, isLoading: true, user: null },
}))

vi.mock('@/lib/auth', () => ({ useAuth: () => auth }))
vi.mock('@/components/layout/AppLayout', () => ({ AppLayout: () => <div>Protected</div> }))
vi.mock('@/hooks/useEventStream', () => ({ useEventStream: () => ({}) }))
vi.mock('@/hooks/usePageTitle', () => ({ usePageTitle: vi.fn() }))
vi.mock('@/hooks/useShortcut', () => ({ useSequenceShortcut: vi.fn() }))
vi.mock('@tanstack/react-router', async (original) => {
  const router = await original<typeof import('@tanstack/react-router')>()
  const { useLayoutEffect } = await import('react')
  return {
    ...router,
    useNavigate: () => navigation,
    useRouterState: () => ({ location: { pathname: '/settings' } }),
    // TanStack Navigate submits on each new props object, including while the old page is mounted.
    Navigate: (props: object) => {
      useLayoutEffect(() => { navigation(props) }, [props])
      return null
    },
  }
})

afterEach(cleanup)

it('returns to sign-in once while the signed-out page is still mounted', () => {
  const Layout = Route.options.component!
  const client = new QueryClient()
  const view = () => <QueryClientProvider client={client}><Layout /></QueryClientProvider>
  const { rerender, queryByText } = render(view())
  expect(navigation).not.toHaveBeenCalled()
  auth.isLoading = false
  rerender(view())
  rerender(view())
  rerender(view())
  expect(queryByText('Protected')).toBeNull()
  expect(navigation).toHaveBeenCalledTimes(1)
  expect(navigation).toHaveBeenCalledWith({ to: '/login', replace: true })
})
