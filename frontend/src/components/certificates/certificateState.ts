import type { DeviceCertResponse } from '@/lib/certificatesApi'
import { counted, groupsOf } from '@/lib/utils'

const DAY = 864e5
const IN_USE = ['deployed', 'expiring', 'expired']
export const daysLeft = (cert: { not_valid_after: string }) => Math.ceil((Date.parse(cert.not_valid_after) - Date.now()) / DAY)

export const inUse = (cert: DeviceCertResponse) => IN_USE.includes(cert.status)
/** Installed and not past its date. The server does not change a status when a date passes. */
export const working = (cert: DeviceCertResponse) => inUse(cert) && daysLeft(cert) > 0

export function stateOf(cert: DeviceCertResponse): [words: string, color: string] {
  if (inUse(cert)) {
    const days = daysLeft(cert)
    if (days <= 0) return ['Expired', 'text-error']
    if (days <= 30) return ['Expires in ' + counted(days, 'day', 'days'), 'text-warning']
    return ['Installed', 'text-success']
  }
  if (cert.status === 'issued') return ['Not installed yet', 'text-warning']
  if (cert.status === 'deploying') return ['Installing', 'text-text-secondary']
  return [cert.status === 'revoked' ? 'Revoked' : cert.status, 'text-text-muted']
}

/** One certificate per router: the one it uses, or else the newest. The list comes newest first. */
export const currentCerts = (certs: DeviceCertResponse[]) =>
  groupsOf(certs, c => c.device_id).map(own => own.find(inUse) ?? own.find(c => c.status === 'deploying') ?? own[0])
