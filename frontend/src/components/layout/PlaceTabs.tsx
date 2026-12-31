import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { Link, useRouterState } from '@tanstack/react-router'
import { locate, pageTestId, usePlaces } from './places'

/** The pages of the place you are in. A device has its own tabs and shows none of these. */
export function PlaceTabs({ alertBadge }: { alertBadge: ReactNode }) {
  const path = useRouterState({ select: (s) => s.location.pathname })
  const { place, page } = locate(usePlaces(), path)
  const strip = useRef<HTMLElement>(null)
  // On a phone the tabs are wider than the screen. Only the strip moves, never the page.
  useLayoutEffect(() => {
    const nav = strip.current
    const active = nav?.querySelector('[aria-current]')
    if (!nav || !active) return
    const reveal = (center: boolean) => {
      const box = nav.getBoundingClientRect()
      const here = active.getBoundingClientRect()
      const offset = here.left - box.left
      if (center || offset < 0 || offset + here.width > box.width) {
        nav.scrollLeft += offset - (box.width - here.width) / 2
      }
    }
    reveal(true)
    if (typeof ResizeObserver === 'undefined') return
    // Keep a deliberate scroll position when the selected tab is still visible.
    const observer = new ResizeObserver(() => reveal(false))
    observer.observe(nav)
    return () => observer.disconnect()
  }, [page?.href, place?.name])
  if (!place || /^\/tenants\/[^/]+\/devices\/[^/]+/.test(path)) return null
  return (
    <nav ref={strip} aria-label={place.name} className="place-tabs">
      {place.pages.map((item) => (
        <Link
          key={item.href}
          to={item.href}
          activeOptions={{ exact: true }}
          data-testid={pageTestId(item)}
          aria-current={item === page ? 'page' : undefined}
        >
          {item.label}
          {/* The space keeps the two words apart when the link is read aloud. */}
          {item.vendor && <span className="sr-only"> {item.vendor}</span>}
          {item.href === '/alerts' && alertBadge}
        </Link>
      ))}
    </nav>
  )
}
