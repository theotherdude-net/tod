import { fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { FleetDevice } from '@/lib/api'
import { FleetMap } from './FleetMap'

vi.mock('@/components/ui/device-link', () => ({ DeviceLink: () => null }))
vi.mock('@tanstack/react-router', () => ({ Link: () => null }))

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('updates existing Leaflet clusters for failure, maintenance and recovery', async () => {
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    disconnect() {}
  })
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(800)
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(600)
  const devices = ['a', 'b', 'c'].map(id => ({
    id, hostname: id, status: 'online', latitude: 42.5, longitude: id === 'c' ? -88 : -89,
  } as FleetDevice))
  const map = (status: string, maintenance = false) => (
    <FleetMap devices={devices} tenantId="org"
      exceptions={status === 'online' ? {} : { a: { status, maintenance }, c: { status, maintenance } }} />
  )
  const { container, rerender } = render(map('online'))
  const label = () => container.querySelector('.tod-cluster span')?.getAttribute('title')
  await waitFor(() => expect(label()).toContain('2 online'))
  const single = () => container.querySelector('.leaflet-marker-icon[title="c"]')
  expect(single()?.classList.contains('tod-marker-online')).toBe(true)
  fireEvent.click(single()!)
  const card = () => container.querySelector('aside')
  expect(card()?.textContent).toContain('Online')
  const pane = container.querySelector('.leaflet-map-pane')
  rerender(map('offline'))
  await waitFor(() => expect(label()).toContain('1 online · 1 offline'))
  expect(single()?.classList.contains('tod-marker-offline')).toBe(true)
  rerender(map('offline', true))
  await waitFor(() => expect(label()).toContain('0 offline · 1 maintenance'))
  expect(single()?.classList.contains('tod-marker-maintenance')).toBe(true)
  expect(card()?.textContent).toContain('Offline · Maintenance')
  rerender(map('online'))
  await waitFor(() => expect(label()).toContain('2 online'))
  expect(single()?.classList.contains('tod-marker-online')).toBe(true)
  expect(card()?.textContent).toContain('Online')
  fireEvent.click(card()!.querySelector('button')!)
  expect(card()).toBeNull()
  fireEvent.click(container.querySelector('.tod-cluster')!)
  expect(card()?.textContent).toContain('2 devices')
  fireEvent.click(card()!.querySelectorAll('button')[1])
  expect(card()?.textContent).toContain('Online')
  expect(container.querySelector('.leaflet-map-pane')).toBe(pane)
})
