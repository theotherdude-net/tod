import { expect, it } from 'vitest'
import { layoutMap } from './topologyLayout'

const cell = { width: 224, height: 124 }
const look = { cell, vertical: false, ranksep: 110 }
const names = (n: number, from = 0) => Array.from({ length: n }, (_, i) => `d${i + from}`)
type Places = ReturnType<typeof layoutMap>['places']
const shape = (places: Places) => {
  const all = [...places.values()]
  return (Math.max(...all.map((p) => p.x)) + cell.width) / (Math.max(...all.map((p) => p.y)) + cell.height)
}
/** No two devices may cover each other. */
const apart = (places: Places) => {
  const all = [...places.values()]
  return all.every((a, i) => all.slice(i + 1).every((b) =>
    Math.abs(a.x - b.x) >= cell.width - 1 || Math.abs(a.y - b.y) >= cell.height - 1))
}

it.each([
  ['nothing linked', []],
  ['one device with 199 behind it', names(199, 1).map((target) => ({ source: 'd0', target }))],
  ['pairs', names(100).map((source, i) => ({ source, target: `d${i + 100}` }))],
  ['a tree', names(199, 1).map((target, i) => ({ source: `d${Math.floor(i / 8)}`, target }))],
  ['a ring', names(40).map((source, i) => ({ source, target: `d${(i + 1) % 40}` }))],
] as [string, { source: string; target: string }[]][])('places 200 devices once each, apart, in about the shape of a screen: %s', (name, links) => {
  const { places } = layoutMap(names(200), links, [], look)
  expect(places.size).toBe(200)
  expect(apart(places)).toBe(true)
  expect(shape(places)).toBeGreaterThan(0.45)
  // A ring is one long line however it is drawn.
  expect(shape(places)).toBeLessThan(name === 'a ring' ? 10 : 4)
})

it('stands devices with no known link under the range they share', () => {
  const { places, headings } = layoutMap(names(9), [{ source: 'd0', target: 'd1' }],
    [{ network: '192.0.2.0/24', devices: names(5) }, { network: '198.51.100.0/24', devices: ['d1', 'd6'] }], look)
  // d0 and d1 have a link, so the first range lists the other three. One device is not a group.
  expect(headings.map(({ network, count }) => [network, count])).toEqual(
    expect.arrayContaining([['192.0.2.0/24', 3], [null, 4]]))
  expect(headings).toHaveLength(2)
  const range = headings.find((h) => h.network)!
  for (const id of ['d2', 'd3', 'd4']) expect(places.get(id)!.y).toBeGreaterThan(range.y)
})

it('keeps to three columns on a phone', () => {
  const { places } = layoutMap(names(30), [], [], { ...look, vertical: true })
  expect(new Set([...places.values()].map((p) => p.x)).size).toBe(3)
})

it('places nothing when there is nothing', () => {
  expect(layoutMap([], [], [], look)).toEqual({ places: new Map(), headings: [] })
})


it.each([false, true])('keeps the supplied order around a six-device hub (vertical %s)', (vertical) => {
  const order = ['d3', 'd2', 'd5', 'd1', 'd6', 'd4']
  const links = order.map((id, i) => i % 2 ? { source: id, target: 'd0' } : { source: 'd0', target: id })
  links.push({ source: 'd8', target: 'd7' })
  links.forEach((link) => Object.freeze(link))
  Object.freeze(links)
  const { places, headings } = layoutMap(names(11), links, [], { ...look, vertical })

  const first = places.get(order[0])!
  order.forEach((id, i) => expect(places.get(id)).toEqual({
    x: first.x + (i % 3) * cell.width,
    y: first.y + Math.floor(i / 3) * cell.height,
  }))
  expect(places.size).toBe(11)
  expect(apart(places)).toBe(true)
  expect(headings.map((h) => [h.network, h.count])).toEqual([[null, 2]])
})
