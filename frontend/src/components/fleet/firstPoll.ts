import type { FleetDevice } from '@/lib/api'

/**
 * A router or SNMP device that was added by address and that the poller has not reported on.
 * A failed SNMP poll is reported as offline without a time of last contact, so offline is
 * never "not polled". Devices learned from a controller are not polled by address at all.
 */
export const notPolledYet = (d: FleetDevice) =>
  !d.last_seen &&
  d.status !== 'offline' &&
  !d.unifi_linked &&
  (d.device_type === 'routeros' || d.device_type === 'snmp')
