// The map draws names in its own coordinates, so they shrink when it zooms out.
// These two functions keep them readable: one enlarges the text, the other picks
// which names fit.

/** The smallest text on the map, in px at zoom 1, and the smallest it may become. */
const TEXT = 13
const READABLE = 12

/** How much to enlarge a label at this zoom. Steps of 9% avoid a redraw for every wheel event. */
export function labelScale(zoom: number): number {
  const step = 2 ** (Math.floor(Math.log2(zoom) * 8) / 8)
  return Math.max(1, READABLE / (TEXT * step))
}

export interface Label {
  id: string
  /** Center and top of the icon, and its height. A link label has no icon. */
  x: number
  y: number
  icon: number
  /** Size of the text at zoom 1: the name, and the status line below it. */
  width: number
  name: number
  status: number
  /** Not online, or selected. Placed first, and may cover another icon. */
  urgent: boolean
}

export type Shown = 'full' | 'name'

interface Area {
  id: string
  left: number
  right: number
  top: number
  bottom: number
}

const full = ['full'] as const
const withFallback = ['full', 'name'] as const

const overlaps = (a: Area, b: Area) =>
  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom

// Store each area once, by its top. An area fits within one band height,
// so only that band and its two neighbors can contain overlaps.
function rows(height: number) {
  const bands = new Map<number, Area[]>()
  return {
    add(area: Area) {
      const key = Math.floor(area.top / height)
      const row = bands.get(key)
      if (row) row.push(area)
      else bands.set(key, [area])
    },
    collides(area: Area, except?: string) {
      const key = Math.floor(area.top / height)
      for (let offset = -1; offset <= 1; offset++) {
        const row = bands.get(key + offset)
        if (!row) continue
        for (const other of row) {
          if (overlaps(area, other) && other.id !== except) return true
        }
      }
      return false
    },
  }
}

/** Choose the labels to draw at this scale so that none covers another. */
export function placeLabels(labels: readonly Label[], scale: number): Map<string, Shown> {
  const bandHeight = labels.reduce((h, l) => Math.max(h, l.icon, (l.name + l.status) * scale), 1)
  const icons = rows(bandHeight)
  const placed = rows(bandHeight)
  for (const l of labels) {
    if (l.icon > 0) icons.add({ id: l.id, left: l.x - l.icon / 2, right: l.x + l.icon / 2, top: l.y, bottom: l.y + l.icon })
  }
  const shown = new Map<string, Shown>()
  const ordered = [...labels.filter((l) => l.urgent), ...labels.filter((l) => !l.urgent)]
  for (const label of ordered) {
    const top = label.y + label.icon + 4
    // A device in trouble always carries its status in words.
    // A label without a status line has no shorter retry.
    for (const mode of label.urgent || label.status === 0 ? full : withFallback) {
      const height = (label.name + (mode === 'full' ? label.status : 0)) * scale
      const area = { id: label.id, left: label.x - label.width * scale / 2, right: label.x + label.width * scale / 2, top, bottom: top + height }
      if (placed.collides(area)) continue
      if (!label.urgent && icons.collides(area, label.id)) continue
      placed.add(area)
      shown.set(label.id, mode)
      break
    }
  }
  return shown
}
