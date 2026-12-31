// The Dude v2 M2 data model. Keep this projection in sync with scripts/dude_export.py.
// Never evaluate probe text or copy arbitrary fields into a preview.
import {
  layoutLimit,
  unsupported,
  type ImportMode,
  type LayoutFile,
  type DeviceFile,
} from './dudeFormat'

function invalid(): never {
  throw new Error(unsupported)
}
type Value = number | boolean | Uint8Array | number[]
const utf8 = new TextDecoder('utf-8', { fatal: true })
const metrics = [
  ['cpu', 'cpu_usage_available()', 'cpu_usage()'],
  ['memory', 'mem_size() > 0', 'mem_usage()'],
  ['disk', 'hdd_size() > 0', 'hdd_usage()'],
]
const probeKinds = new Map([
  [1, 'ping'],
  [3, 'tcp'],
  [5, 'snmp'],
  [8, 'expression'],
])
const notificationKinds = new Map([
  [1, 'email'],
  [3, 'popup'],
  [4, 'flash'],
  [5, 'beep'],
  [10, 'log'],
])

function fields(blob: Uint8Array) {
  const view = new DataView(blob.buffer, blob.byteOffset, blob.byteLength)
  let pos = 0
  function take(length: number) {
    const start = pos
    pos += length
    if (pos > view.byteLength) invalid()
    return start
  }
  const byte = () => view.getUint8(take(1))
  const size = () => view.getUint16(take(2), true)
  const word = () => view.getUint32(take(4), true)
  const bytes = (n: number) => blob.subarray(take(n), pos)
  if (byte() !== 77 || byte() !== 50) invalid()
  const values = new Map<number, Value>()
  while (pos < view.byteLength) {
    const raw = size() + byte() * 65536
    const key = raw < 0xfe0000 ? raw - 0x100000 : raw
    if (values.has(key)) invalid()
    const tag = byte()
    const kind = tag & 0xf8
    const short = (tag & 1) === 1
    let value: Value
    if (kind === 0) value = short
    else if (kind === 8) value = short ? byte() : word()
    else if (kind === 16) value = Number(view.getBigUint64(take(8), true))
    else if (kind === 24) value = bytes(16)
    else if (kind === 32 || kind === 40 || kind === 48) value = bytes(short ? byte() : size())
    else if (kind === 136 || kind === 144) {
      const count = size()
      const list: number[] = []
      for (let i = 0; i < count; i++)
        list.push(kind === 136 ? word() : Number(view.getBigUint64(take(8), true)))
      value = list
    } else if (kind === 160 || kind === 168 || kind === 176) {
      // No byte-array list is exported. Only its presence is relevant to probe compatibility.
      const count = size()
      for (let i = 0; i < count; i++) take(size())
      value = count > 0
    } else invalid()
    values.set(key, value)
  }
  const integer = (n: unknown) =>
    typeof n === 'number' && Number.isInteger(n) && n >= 0 && n <= 0xffffffff ? n : invalid()
  const num = (key: number) => integer(values.get(key))
  const list = (key: number) => {
    const items = values.get(key)
    if (!Array.isArray(items) || items.length > 500) invalid()
    return items.map(integer)
  }
  const one = (key: number) => {
    const items = list(key)
    return items.length === 1 ? items[0] : invalid()
  }
  const text = (key: number) => {
    const data = values.get(key)
    if (!(data instanceof Uint8Array)) invalid()
    return utf8.decode(data)
  }
  const name = () => {
    const label = text(0xfe0010)
    if (!label || [...label].length > 128 || /[\p{Cc}\p{Cf}]/u.test(label)) invalid()
    return label
  }
  const enabled = (key: number) => {
    const flag = values.get(key)
    if (flag === 0 || flag === 1 || typeof flag === 'boolean') return !!flag
    return invalid()
  }
  const dialogue = () => {
    for (let i = 14010; i < 14017; i++) {
      const value = values.get(i)
      if (value === undefined) invalid()
      if (typeof value === 'object' ? value.length > 0 : value) return true
    }
    return false
  }
  const metric = () => {
    const [test, status, expression] = [14030, 14031, 14032].map(text)
    return (
      metrics.find(
        ([, condition, value]) =>
          test === condition &&
          status === 'if(' + condition + ', "", "down")' &&
          expression === value,
      )?.[0] ?? 'manual'
    )
  }
  return { num, list, one, name, enabled, dialogue, metric }
}

type Layout = LayoutFile['maps'][number]
type Placement =
  | { map: number; node: Layout['nodes'][number] }
  | { map: number; link: Omit<Layout['links'][number], 'interface'> }

export function project(
  rows: Iterable<[number, Uint8Array]>,
  tenant: string,
  mode: ImportMode,
): LayoutFile | DeviceFile {
  const doc: LayoutFile = {
    format: 'tod-dude-v2',
    tenant,
    devices: [],
    maps: [],
    probes: [],
    notifications: [],
    services: [],
  }
  const maps = new Map<number, Layout>()
  const interfaces = new Map<number, number | null>()
  const placements: Placement[] = []
  const seen = new Set<number>()
  let count = 0
  let budget = layoutLimit
  const encoder = new TextEncoder()
  function append<T>(list: T[], maximum: number, value: T) {
    budget -= encoder.encode(JSON.stringify(value)).length
    if (list.length >= maximum || budget < 0) invalid()
    list.push(value)
  }
  for (const [id, blob] of rows) {
    if (++count > 50000 || blob.length > 1024 * 1024) invalid()
    const f = fields(blob)
    const kind = f.one(0xff0001)
    if (![10, 13, 15, 17, 24, 31, 74].includes(kind)) continue
    if (f.num(0xfe0001) !== id || seen.has(id)) invalid()
    seen.add(id)
    if (kind === 15) {
      const ip = f.one(8000)
      append(doc.devices, 500, {
        id,
        name: f.name(),
        ip: [0, 8, 16, 24].map((b) => (ip >>> b) & 255).join('.'),
      })
    } else if (mode === 'devices') continue
    else if (kind === 10) {
      const map: Layout = {
        id,
        name: f.name(),
        interval: f.num(25077),
        timeout: f.num(25078),
        attempts: f.num(25079),
        notifications: f.list(25081),
        nodes: [],
        links: [],
      }
      maps.set(id, map)
      append(doc.maps, 500, map)
    } else if (kind === 13) {
      const probe = probeKinds.get(f.num(14000)) ?? 'manual'
      const oid = f.list(14020).join('.')
      if (oid.length > 512) invalid()
      append(doc.probes, 2000, {
        id,
        name: f.name(),
        kind: probe,
        port: f.num(14002),
        oid,
        metric: probe === 'expression' ? f.metric() : null,
        dialogue: f.dialogue(),
      })
    } else if (kind === 17) {
      append(doc.services, 10000, {
        id,
        device: f.num(12001),
        probe: f.num(12003),
        enabled: f.enabled(12000),
        notifications: f.list(12009),
      })
    } else if (kind === 24) {
      append(doc.notifications, 500, {
        id,
        name: f.name(),
        kind: notificationKinds.get(f.num(16001)) ?? 'manual',
        enabled: f.enabled(16000),
        port: f.num(16005),
        transitions: f.list(16021),
      })
    } else if (kind === 31) {
      interfaces.set(id, f.num(22000) === 1 ? f.num(22002) : null)
    } else {
      const map = f.num(24000)
      const item = f.num(24002)
      if (item === 1) {
        placements.push({
          map,
          link: { id: f.num(24029), source: f.num(24027), target: f.num(24028) },
        })
      } else if (item === 0 && [0, 2].includes(f.num(24003))) {
        placements.push({
          map,
          node: {
            id,
            ref: f.num(24004),
            submap: f.num(24003) === 2,
            x: f.num(24005) | 0,
            y: f.num(24006) | 0,
          },
        })
      } else invalid()
    }
  }
  if (!doc.devices.length) invalid()
  if (mode === 'devices')
    return {
      format: 'tod-dude-v1',
      tenant,
      devices: doc.devices.map(({ name, ip }) => ({ hostname: name, ip_address: ip })),
    }
  if (!doc.maps.length) invalid()
  // A map, its place markers and its links need not appear in that order.
  for (const p of placements) {
    const map = maps.get(p.map)
    if (!map) invalid()
    if ('node' in p) append(map.nodes, 2000, p.node)
    else {
      const index = interfaces.get(p.link.id)
      if (index === undefined) invalid()
      append(map.links, 5000, { ...p.link, interface: index })
    }
  }
  if (encoder.encode(JSON.stringify(doc)).length > layoutLimit) invalid()
  return doc
}
