import { Box, Network, Router, Server, Wifi } from 'lucide-react'

export type DeviceKind = 'router' | 'switch' | 'access point' | 'server' | 'unknown'

export const kinds = {
  router: ['Router', Router],
  switch: ['Switch', Network],
  'access point': ['Access point', Wifi],
  server: ['Server', Server],
  unknown: ['Unknown kind', Box],
} as const

// Product families of the vendors TOD reads a model from, by the start of the model.
// Words elsewhere in the text say nothing certain, so they never decide a kind.
const families: [DeviceKind, RegExp][] = [
  ['router', /^(CCR\d|CHR\b|hEX\b|L009|RB(450|750|760|850|951|1[12]00|2011|3011|4011|5009))/],
  ['router', /^(UDR|UDM|UXG|UCG|USG)|^(UniFi )?Dream (Router|Machine|Wall)\b/],
  ['switch', /^(CRS|CSS)\d/],
  ['switch', /^USW\b|^US-\d/],
  ['access point', /^[chmw]AP(?![a-z])/],
  ['access point', /^(UAP|U6|U7)\b/],
  ['server', /^Proxmox (Node|Virtual machine|Container)\b/],
]

/** Decide what a device is from its model alone. A model TOD does not know is unknown. */
export function deviceKind(model: string | null): DeviceKind {
  const text = (model ?? '').trim().replace(/^RouterOS /, '')
  return families.find(([, pattern]) => pattern.test(text))?.[0] ?? 'unknown'
}
