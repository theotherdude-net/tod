import { afterEach, expect, it, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { PlaceTabs } from './PlaceTabs'

const pages = [{ label: 'Settings', href: '/settings' }, { label: 'VPN', href: '/vpn' }]
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to, 'aria-current': current }: { children: string; to: string; 'aria-current'?: 'page' }) => <a href={to} aria-current={current}>{children}</a>,
  useRouterState: () => '/vpn',
}))
vi.mock('./places', () => ({ usePlaces: () => [], locate: () => ({ place: { name: 'Settings', pages }, page: pages[1] }), pageTestId: () => undefined }))
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('brings the current page into view when the tabs are wider than the screen', () => {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return (this.textContent === 'VPN' ? { left: 500, width: 60 } : { left: 10, width: 300 }) as DOMRect
  })
  render(<PlaceTabs alertBadge={null} />)
  // Centered: 490 into the strip, less half the room left beside it.
  expect(screen.getByRole('navigation').scrollLeft).toBe(370)
})

it('reveals a clipped active tab after resizing and leaves a visible selection alone', () => {
  let notify = () => {}
  let width = 900
  let offset = 420
  const disconnect = vi.fn()
  const observe = vi.fn()
  vi.stubGlobal('ResizeObserver', class {
    constructor(change: () => void) { notify = change }
    observe = observe
    disconnect = disconnect
  })
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return this.hasAttribute('aria-current')
      ? DOMRect.fromRect({ x: 20 + offset, width: 60 })
      : DOMRect.fromRect({ x: 20, width })
  })
  const view = render(<PlaceTabs alertBadge={null} />)
  const nav = screen.getByRole('navigation')
  expect(nav.scrollLeft).toBe(0)
  width = 300
  notify()
  expect(nav.scrollLeft).toBe(300)
  expect(observe).toHaveBeenCalledWith(nav)
  offset = 75
  notify()
  expect(nav.scrollLeft).toBe(300)
  offset = -10
  notify()
  expect(nav.scrollLeft).toBe(170)
  view.unmount()
  expect(disconnect).toHaveBeenCalled()
})
