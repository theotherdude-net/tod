import { describe, expect, it } from 'vitest'
import L from 'leaflet'
import { createClusterIcon } from './cluster'

function draw(states: string[]) {
  const markers = states.map(state => L.marker([0, 0], {
    icon: L.divIcon({ className: 'tod-marker-' + state }),
  }))
  return createClusterIcon({ getAllChildMarkers: () => markers } as L.MarkerCluster).createIcon()
}

describe('fleet clusters', () => {
  it('shows the total and only counts unplanned outages', () => {
    const icon = draw(['online', 'offline', 'maintenance', 'unknown'])
    expect(icon.firstChild?.firstChild?.textContent).toBe('4')
    expect(icon.querySelector('b')?.textContent).toBe('1↓')
    expect(icon.querySelector('span')?.title).toBe('1 online · 1 offline · 1 maintenance · 1 unknown')
    expect(icon.innerHTML).toContain('--warning')
  })
  it.each([
    ['offline', 'error'], ['online', 'success'], ['maintenance', 'info'], ['unknown', 'unknown'],
  ])('keeps %s distinct alongside maintenance', (status, tone) => {
    const icon = draw([status, 'maintenance'])
    expect(icon.innerHTML).toContain('--' + tone)
    expect(!!icon.querySelector('b')).toBe(status === 'offline')
  })
})
