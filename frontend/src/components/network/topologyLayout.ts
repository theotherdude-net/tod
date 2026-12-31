import dagre from '@dagrejs/dagre'

/** Where everything stands on the map. Sizes are in map units at zoom 1. */
export interface Size { width: number; height: number }
interface Link { source: string; target: string }
interface Place { x: number; y: number }
interface Box extends Size { places: Map<string, Place> }

/** From this many end devices on one device, they stand in a block instead of one long line. */
const FAN = 6
const HEADING = 44
const BETWEEN = 90

/** Rows of devices, a little wider than tall. */
function grid(ids: string[], cell: Size, columns = Math.ceil(Math.sqrt(ids.length * 1.4))): Box {
  const across = Math.min(columns, ids.length)
  return {
    width: across * cell.width,
    height: Math.ceil(ids.length / across) * cell.height,
    places: new Map(ids.map((id, i) => [id, { x: (i % across) * cell.width, y: Math.floor(i / across) * cell.height }])),
  }
}

function append<T>(byDevice: Map<string, T[]>, id: string, item: T) {
  const items = byDevice.get(id)
  if (items) items.push(item)
  else byDevice.set(id, [item])
}

function groups(links: Link[]): Link[][] {
  const near = new Map<string, Link[]>()
  for (const link of links) for (const end of [link.source, link.target]) append(near, end, link)
  const seen = new Set<string>()
  const found: Link[][] = []
  for (const start of near.keys()) {
    if (seen.has(start)) continue
    seen.add(start)
    const mine = new Set<Link>()
    const next = [start]
    while (next.length) {
      for (const link of near.get(next.pop()!)!) {
        mine.add(link)
        for (const end of [link.source, link.target]) if (!seen.has(end)) { seen.add(end); next.push(end) }
      }
    }
    found.push([...mine])
  }
  return found
}

/** One connected group, with the end devices of a busy device folded into a block beside it. */
function connected(links: Link[], cell: Size, vertical: boolean, ranksep: number): Box {
  const degree = new Map<string, number>()
  for (const { source, target } of links) for (const id of [source, target]) degree.set(id, (degree.get(id) ?? 0) + 1)
  const ends = new Map<string, string[]>()
  for (const { source, target } of links) {
    const [hub, end] = degree.get(target) === 1 ? [source, target] : [target, source]
    if (degree.get(end) === 1 && degree.get(hub)! > 1) append(ends, hub, end)
  }
  const blocks = new Map([...ends].filter(([, ids]) => ids.length >= FAN)
    .map(([hub, ids]) => [`block of ${hub}`, { hub, ids, box: grid(ids, cell, vertical ? 3 : undefined) }]))
  const folded = new Set([...blocks.values()].flatMap(({ ids }) => ids))

  const g = new dagre.graphlib.Graph()
  g.setDefaultEdgeLabel(() => ({}))
  g.setGraph({ rankdir: vertical ? 'TB' : 'LR', nodesep: 0, ranksep, ranker: 'network-simplex' })
  for (const id of degree.keys()) if (!folded.has(id)) g.setNode(id, { ...cell })
  for (const { source, target } of links) if (!folded.has(source) && !folded.has(target)) g.setEdge(source, target)
  for (const [id, { hub, box }] of blocks) {
    g.setNode(id, { width: box.width, height: box.height })
    g.setEdge(hub, id)
  }
  dagre.layout(g)
  const places = new Map<string, Place>()
  for (const id of g.nodes()) {
    const at = g.node(id)
    const corner = { x: at.x - at.width / 2, y: at.y - at.height / 2 }
    const block = blocks.get(id)
    if (!block) places.set(id, corner)
    else for (const [end, p] of block.box.places) places.set(end, { x: corner.x + p.x, y: corner.y + p.y })
  }
  return { width: g.graph().width ?? 0, height: g.graph().height ?? 0, places }
}

export interface Heading { id: string; network: string | null; count: number }

/**
 * Connected groups first, then the devices with no known link, under the address range they share.
 * Boxes fill rows from the largest down, in about the shape of the screen.
 */
export function layoutMap(
  ids: string[],
  links: Link[],
  ranges: { network: string; devices: string[] }[],
  { cell, vertical, ranksep }: { cell: Size; vertical: boolean; ranksep: number },
): { places: Map<string, Place>; headings: (Heading & Place)[] } {
  const linked = new Set(links.flatMap((link) => [link.source, link.target]))
  const left = new Set(ids.filter((id) => !linked.has(id)))
  const boxes: (Box & { heading?: Heading })[] = groups(links).map((group) => connected(group, cell, vertical, ranksep))
  const under = (network: string | null, members: string[]) => {
    const box = grid(members, cell, vertical ? 3 : undefined)
    boxes.push({
      width: box.width,
      height: box.height + HEADING,
      places: new Map([...box.places].map(([id, p]) => [id, { x: p.x, y: p.y + HEADING }])),
      heading: { id: `range ${network ?? 'other'}`, network, count: members.length },
    })
  }
  for (const { network, devices } of ranges) {
    const members = devices.filter((id) => left.has(id))
    if (members.length > 1) {
      members.forEach((id) => left.delete(id))
      under(network, members)
    }
  }
  if (left.size) under(null, [...left])

  const area = boxes.reduce((sum, box) => sum + (box.width + BETWEEN) * (box.height + BETWEEN), 0)
  const wide = vertical ? cell.width * 3 : Math.max(Math.sqrt(area * 1.9), ...boxes.map((box) => box.width))
  boxes.sort((a, b) => b.height - a.height)
  const places = new Map<string, Place>()
  const headings: (Heading & Place)[] = []
  let x = 0, y = 0, row = 0
  for (const box of boxes) {
    if (x && x + box.width > wide) { x = 0; y += row + BETWEEN; row = 0 }
    for (const [id, p] of box.places) places.set(id, { x: x + p.x, y: y + p.y })
    if (box.heading) headings.push({ ...box.heading, x, y })
    x += box.width + BETWEEN
    row = Math.max(row, box.height)
  }
  return { places, headings }
}
