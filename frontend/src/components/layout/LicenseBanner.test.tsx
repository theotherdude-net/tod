import { fireEvent, render, screen, act } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { LicenseBanner, LicenseNotice } from './LicenseBanner'

const state = vi.hoisted(() => ({ root: true, about: false, customers: 0 }))
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string, children: string }) => <a href={to}>{children}</a>,
  useRouterState: () => state.about,
}))
vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { id: 'reviewer' } }),
  isSuperAdmin: () => state.root,
}))
vi.mock('@tanstack/react-query', () => ({
  useQuery: () => ({ data: { customer_orgs: state.customers, over_org_limit: state.customers > 0 } }),
}))

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  Object.assign(state, { root: true, about: false, customers: 0 })
})

it('reports the customer count and links to ownership review before assuming a purchase', () => {
  const view = render(<LicenseBanner />)
  expect(screen.queryByRole('status')).toBeNull()
  for (const [customers, label] of [[1, '1 customer'], [3, '3 customers']] as const) {
    state.customers = customers
    view.rerender(<LicenseBanner />)
    expect(screen.getByRole('status')).toHaveTextContent('TOD counts ' + label + ' for MSP licensing.')
    expect(screen.getByRole('link', { name: 'Review ownership' })).toHaveAttribute('href', '/about')
  }
  state.about = true
  view.rerender(<LicenseBanner />)
  expect(screen.queryByRole('status')).toBeNull()
  state.about = false
  state.root = false
  view.rerender(<LicenseBanner />)
  expect(screen.queryByRole('status')).toBeNull()
})

it('remembers dismissal across reloads and returns after 24 hours on an open page', () => {
  vi.useFakeTimers()
  const store = new Map()
  vi.stubGlobal('localStorage', { getItem: store.get.bind(store), setItem: store.set.bind(store) })
  const notice = <LicenseNotice message="Your MSP term has ended." userId="a" issues="over_limit" />
  const page = render(notice)
  expect(screen.getByRole('status')).toHaveTextContent('Your MSP term has ended. Monitoring continues.')
  expect(screen.getByRole('link')).toHaveAttribute('href', '/about')
  fireEvent.click(screen.getByRole('button'))
  page.unmount()
  act(() => vi.advanceTimersByTime(86_400_000 - 1))
  render(notice)
  expect(screen.queryByRole('status')).toBeNull()
  act(() => vi.advanceTimersByTime(1))
  expect(screen.getByRole('status')).toBeVisible()
})

it('keeps new issues and other users visible', () => {
  vi.stubGlobal('localStorage', { getItem: () => JSON.stringify({ issues: 'over_limit', until: Date.now() + 5000 }) })
  render(<LicenseNotice message="Your MSP term has ended." userId="a" issues="key_invalid" />)
  expect(screen.getByRole('status')).toBeVisible()
})
