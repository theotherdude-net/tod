import { expect, it } from 'vitest'
import { labelScale, placeLabels, type Label } from './topologyLabels'

const zooms = Array.from({ length: 193 }, (_, i) => 0.08 + i / 100)

it('keeps text at 12 px or more at every zoom the map allows', () => {
  for (const zoom of zooms) {
    // The status line is the smallest text on the map.
    const px = 13 * labelScale(zoom) * zoom
    expect(px).toBeGreaterThanOrEqual(12)
    if (zoom < 0.9) expect(px).toBeLessThan(13.5)
  }
})

it('does not enlarge text that is already readable', () => {
  expect(labelScale(1)).toBe(1)
  expect(labelScale(2)).toBe(1)
})

const column = (count: number, offline: number[] = []): Label[] =>
  Array.from({ length: count }, (_, i) => ({
    id: `d${i}`, x: 100, y: i * 136, icon: 48, width: 90, name: 20, status: 16, urgent: offline.includes(i),
  }))

const box = (l: Label, mode: string, scale: number) => {
  const height = (mode === 'full' ? l.name + l.status : l.name) * scale
  return { left: l.x - (l.width * scale) / 2, right: l.x + (l.width * scale) / 2, top: l.y + l.icon + 4, bottom: l.y + l.icon + 4 + height }
}

it.each([5, 24, 25, 200])('never lets two of %i labels overlap', (count) => {
  const labels = column(count, [3])
  for (const zoom of [0.08, 0.12, 0.2, 0.3, 0.5, 0.8, 1]) {
    const scale = labelScale(zoom)
    const shown = placeLabels(labels, scale)
    const boxes = labels.filter((l) => shown.has(l.id)).map((l) => box(l, shown.get(l.id)!, scale))
    boxes.forEach((a, i) => boxes.slice(i + 1).forEach((b) => {
      expect(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top).toBe(true)
    }))
  }
})

it('names every device when there is room', () => {
  const shown = placeLabels(column(24), labelScale(0.5))
  expect([...shown.values()]).toEqual(Array(24).fill('full'))
})

it('drops the word for healthy devices before it drops their names', () => {
  const shown = placeLabels(column(24), labelScale(0.25))
  expect(shown.size).toBe(24)
  expect(shown.get('d0')).toBe('name')
})

it('names a device in trouble first, with its status in words', () => {
  const shown = placeLabels(column(200, [101]), labelScale(0.08))
  expect(shown.get('d101')).toBe('full')
})

it('gives the same answer for the same devices', () => {
  const labels = column(60, [7, 8])
  expect([...placeLabels(labels, 5)]).toEqual([...placeLabels(labels, 5)])
})


it('allows touching edges but keeps a neighboring icon and a placed name clear', () => {
  const device = { id: 'd', x: -20, y: -100, icon: 48, width: 90, name: 20, status: 16, urgent: false }
  const link = { ...device, id: 'link', icon: 0, y: -16, status: 0 }
  // The device text ends at -12, exactly where the link text begins.
  expect([...placeLabels([device, link], 1)]).toEqual([['d', 'full'], ['link', 'full']])
  expect([...placeLabels([device, { ...link, y: -16.5 }], 1)]).toEqual([['d', 'full']])
  const next = { ...device, id: 'next', y: -13 }
  expect(placeLabels([device, next], 1).get('d')).toBe('name')
  expect(placeLabels([{ ...device, urgent: true }, next], 1).get('d')).toBe('full')
})

it('checks wide, scaled labels against previously placed labels in either direction', () => {
  const [a, b] = column(2)
  const link = { ...a, id: 'link', x: 650, y: 120, icon: 0, width: 300, name: 28, status: 0 }
  const selected = { ...b, urgent: true }
  const shown = placeLabels(Object.freeze([link, selected]), 3)
  expect([...shown]).toEqual([['d1', 'full']])
})
