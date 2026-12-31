import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { DeviceLink } from '@/components/ui/device-link'
import { PageHeader } from '@/components/ui/page-header'
import { canWrite, isSuperAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { firmwareApi, type DeviceFirmwareStatus, type FirmwareOverview, type FirmwareVersionGroup } from '@/lib/firmwareApi'
import { useUIStore } from '@/lib/store'
import { cn, counted, groupsOf } from '@/lib/utils'
import { UpgradeDialog, type Offer } from './UpgradeDialog'
import { UpgradeHistory } from './UpgradeHistory'
import { UpgradeProgressModal, type Shown } from './UpgradeProgressModal'

const SHOWN = 50
const newestFirst = (a: FirmwareVersionGroup, b: FirmwareVersionGroup) =>
  Number(a.version === 'unknown') - Number(b.version === 'unknown') || b.version.localeCompare(a.version, 'en', { numeric: true })
const waiting = (d: DeviceFirmwareStatus) => !d.is_up_to_date && !!d.routeros_version && !!d.architecture && !!d.latest_version

/** One offer per channel and release: a router is only ever sent its own channel's. */
function offersFor(devices: DeviceFirmwareStatus[]): Offer[] {
  return groupsOf(devices.filter(waiting), d => d.channel + ' ' + d.latest_version)
    .map(own => ({ version: own[0].latest_version!, channel: own[0].channel, devices: own }))
    .sort((a, b) => b.devices.length - a.devices.length)
}

function summaryOf({ total, up_to_date, outdated, unknown }: FirmwareOverview['summary']) {
  if (!total) return 'This organization has no RouterOS devices.'
  return [
    up_to_date === total ? 'Every router is up to date.' : `${up_to_date} of ${counted(total, 'router', 'routers')} ${up_to_date === 1 ? 'is' : 'are'} up to date.`,
    outdated && `${outdated} can be upgraded.`,
    unknown && `TOD could not check ${unknown}.`,
  ].filter(Boolean).join(' ')
}

function stateOf(d: DeviceFirmwareStatus) {
  if (d.is_newer) return `ahead of ${d.channel}, which is at ${d.latest_version}`
  if (d.is_up_to_date) return 'up to date'
  if (waiting(d)) return `${d.latest_version} available`
  return d.routeros_version ? 'not checked' : 'version not read yet'
}

function Version({ group, tenantId }: { group: FirmwareVersionGroup; tenantId: string }) {
  const [open, setOpen] = useState(false)
  const [all, setAll] = useState(false)
  const behind = group.devices.filter(waiting).length
  return (
    <li>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-3 px-6 py-3 text-left hover:bg-elevated/60">
        <ChevronRight aria-hidden className={cn('size-4 shrink-0 text-text-muted', open && 'rotate-90')} />
        <span className="flex-1 font-medium">{group.version === 'unknown' ? 'Version not read yet' : group.version}</span>{' '}
        {behind > 0 && <span className="text-warning">{behind} can be upgraded</span>}{' '}
        <span className="min-w-20 text-right text-text-secondary">{counted(group.count, 'router', 'routers')}</span>
      </button>
      {open && (
        <ul className="border-t border-border-subtle pb-2">
          {group.devices.slice(0, all ? undefined : SHOWN).map(d => (
            <li key={d.id} className="flex flex-wrap gap-x-4 py-2 pl-[3.25rem] pr-6">
              <span className="min-w-0 flex-1 basis-40 font-medium [overflow-wrap:anywhere]">
                <DeviceLink tenantId={tenantId} deviceId={d.id}>{d.hostname}</DeviceLink>
              </span>
              <span className="text-text-secondary">{[d.model, d.architecture, d.serial_number].filter(Boolean).join(', ')}</span>
              <span className="text-text-secondary sm:min-w-56 sm:text-right">{stateOf(d)}</span>
            </li>
          ))}
          {!all && group.devices.length > SHOWN && (
            <li className="pl-10"><Button variant="ghost" size="sm" onClick={() => setAll(true)}>Show all {group.devices.length}</Button></li>
          )}
        </ul>
      )}
    </li>
  )
}

function OrganizationFirmware({ tenantId, writable }: { tenantId: string; writable: boolean }) {
  const [offer, setOffer] = useState<Offer | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const { data, error, refetch } = useQuery({
    queryKey: ['firmware-overview', tenantId],
    queryFn: () => firmwareApi.getFirmwareOverview(tenantId),
    refetchInterval: 60_000,
  })
  if (!data) {
    return error ? (
      <p role="alert" className="mt-4">
        {getErrorMessage(error, 'The firmware versions did not load.')}{' '}
        <Button size="sm" variant="secondary" onClick={() => void refetch()}>Try again</Button>
      </p>
    ) : <p role="status" className="mt-2 text-text-secondary">Loading versions…</p>
  }
  const offers = offersFor(data.devices)
  return (
    <>
      <p className="mt-2 text-text-secondary">{summaryOf(data.summary)}</p>
      {offers.length > 0 && (
        <ul className="mt-6 divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel" aria-label="Upgrades available">
          {offers.map(o => (
            <li key={o.channel + o.version} className="flex flex-wrap items-center gap-4 px-6 py-4">
              <div className="min-w-0 flex-1">
                <p className="font-medium">RouterOS {o.version}</p>
                <p className="mt-0.5 text-sm text-text-secondary">
                  Latest {o.channel} release of version {o.version.split('.')[0]}, for {counted(o.devices.length, 'router', 'routers')}
                </p>
              </div>
              {writable && <Button variant="secondary" onClick={() => setOffer(o)}>Choose routers…</Button>}
            </li>
          ))}
        </ul>
      )}
      {data.version_groups.length > 0 && (
        <section className="mt-8 text-sm" aria-labelledby="running">
          <h2 id="running" className="mb-2 font-semibold">Running now</h2>
          <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
            {[...data.version_groups].sort(newestFirst).map(g => <Version key={g.version} group={g} tenantId={tenantId} />)}
          </ul>
        </section>
      )}
      {writable && <UpgradeHistory tenantId={tenantId} onOpen={setShown} />}
      {offer && (
        <UpgradeDialog tenantId={tenantId} offer={offer} onClose={() => setOffer(null)}
          onStarted={started => { setOffer(null); setShown(started) }} />
      )}
      {shown && <UpgradeProgressModal tenantId={tenantId} shown={shown} onClose={() => setShown(null)} />}
    </>
  )
}

export function FirmwarePage() {
  const { user } = useAuth()
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  return (
    <>
      <PageHeader>Firmware</PageHeader>
      {tenantId
        ? <OrganizationFirmware key={tenantId} tenantId={tenantId} writable={canWrite(user)} />
        : <p className="mt-2 text-text-secondary">Select an organization in the header to view firmware status.</p>}
    </>
  )
}
