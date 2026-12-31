type Named = { id: number; name: string }
export type Item = { id: number; ref: number; submap: boolean; x: number; y: number }
type Layout = Named & {
  interval: number
  timeout: number
  attempts: number
  notifications: number[]
  nodes: Item[]
  links: {
    id: number
    source: number
    target: number
    interface: number | null
  }[]
}
export type Probe = Named & {
  kind: string
  metric: string | null
  port: number
  oid: string
  dialogue: boolean
}
export type DudeLayout = {
  tenant: string
  devices: (Named & { ip: string })[]
  maps: Layout[]
  services: {
    id: number
    device: number
    probe: number
    enabled: boolean
    notifications: number[]
  }[]
  probes: Probe[]
  notifications: (Named & {
    kind: string
    port: number
    enabled: boolean
    transitions: number[]
  })[]
}

export type LayoutFile = DudeLayout & { format: 'tod-dude-v2' }
export type DeviceFile = {
  format: 'tod-dude-v1'
  tenant: string
  devices: { hostname: string; ip_address: string }[]
}
export type ImportMode = 'layout' | 'devices'
export const archiveLimit = 64 * 1024 * 1024
export const layoutLimit = 2 * 1024 * 1024
export const archiveSizeError =
  'Choose a Dude export under 64 MiB, including its uncompressed contents.'
export const unsupported =
  'Choose a supported Dude database export. RouterOS backups and configuration scripts cannot be imported.'
