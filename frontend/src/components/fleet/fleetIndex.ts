import type { FleetDevice as Device } from '@/lib/api'

export const family = (d: Device) =>
  d.unifi_linked
    ? 'UniFi'
    : d.device_type === 'proxmox'
      ? 'Proxmox VE'
      : d.device_type === 'routeros'
        ? 'MikroTik'
        : d.device_type === 'snmp'
          ? 'SNMP'
          : 'Other'
export const needsReview = (d: Device) => !d.in_maintenance && (d.status !== 'online' || !!d.stale)

/** WinBox and SSH reach a router that is up, for someone allowed to change it. */
export const connectable = (d: Device, write: boolean) =>
  write && d.device_type === 'routeros' && d.status === 'online'
