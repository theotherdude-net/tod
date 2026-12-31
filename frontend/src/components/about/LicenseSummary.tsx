import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { licenseOrganizations, saveOwnOrganizations, type LicenseOrganization, type LicenseStatus } from '@/lib/settingsApi'

import { getErrorMessage } from '@/lib/errors'
import { tiers } from '@/lib/licenseTiers'

const SHOWN = 50

export function LicenseSummary({ license: l, showWarnings=true }: { license: LicenseStatus; showWarnings?:boolean }) {
  const warnings = [
    l.key_invalid && 'The stored key is unreadable or its signature is invalid. Community limits are shown.',
    l.over_limit && `Device count exceeds the limit of ${l.licensed_devices}.`,
    l.over_org_limit && (l.max_customer_orgs === 0 ? 'Managing a customer’s network requires MSP coverage. For your own branch, mark its organization as Owned below.' : `Customers exceed the limit of ${l.max_customer_orgs}. Check ownership or MSP coverage.`),
    l.updates_expired && `Your updates ended on ${l.updates_until}. This version was released on ${l.release_date}.`,
    l.term_expired && `Your annual MSP term ended on ${l.updates_until}.`,
  ].filter(Boolean)

  return (
    <div className="space-y-1 text-sm text-text-secondary break-words">
      <p className="font-medium text-text-primary">{tiers[l.tier]}{l.licensee && ` · ${l.licensee}`}</p>
      <p>Devices · {l.actual_devices} / {l.licensed_devices ?? 'unlimited'}</p>
      <p>Customers · {l.customer_orgs}{l.max_customer_orgs !== 0 && ' / ' + (l.max_customer_orgs ?? 'unlimited')}</p>
      {l.licensee && <p>Updates through · {l.updates_until ?? 'All future releases'}</p>}
      {l.msp_annual_usd && l.over_org_limit && (
        <p>MSP coverage for this count costs ${l.msp_annual_usd} per year. Each extra customer costs $50 until the next tier.</p>
      )}
      {l.tier === 'commercial' && <p>Resume updates for $149 a year, even after a lapse. No back fees.</p>}
      {showWarnings && warnings.length > 0 && (
        <div role="alert" className="space-y-1 text-text-secondary">
          {warnings.map(message => <p key={String(message)}>{message}</p>)}
          <p>Monitoring continues.</p>
        </div>
      )}
    </div>
  )
}

export function OwnOrganizations() {
  const client = useQueryClient()
  const [selected, setSelected] = useState<LicenseOrganization[] | null>(null)
  const [filter, setFilter] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const queryKey = ['license-organizations']
  const orgs = useQuery({ queryKey, queryFn: licenseOrganizations, gcTime: 0 })
  const save = useMutation({
    mutationFn: saveOwnOrganizations,
    onSuccess: async () => {
      await Promise.all([client.invalidateQueries({ queryKey }), client.invalidateQueries({ queryKey: ['license-status'] })])
      setSelected(null)
      setEditing(null)
    },
  })
  const rows = selected ?? orgs.data ?? []
  const visible = rows.filter(row => row.name.toLowerCase().includes(filter.trim().toLowerCase()))
  const groups = [...new Set(rows.filter(row => !row.own && row.group).map(row => row.group))]
  function update(id: string, changes: Partial<LicenseOrganization>) {
    setSelected(rows.map(row => row.id === id ? { ...row, ...changes } : row))
  }

  return (
    <div className="text-sm text-text-secondary">
      <h2 className="text-base font-semibold text-text-primary">Ownership and customer groups</h2>
      <p className="my-3">Mark your infrastructure and affiliates as owned. Each other organization counts as one customer unless you assign a shared group.</p>
      <details className="mb-3">
        <summary className="cursor-pointer text-accent">How counting works</summary>
        <p className="mt-2">A WISP counts a subscriber only when managing the subscriber’s own network. Group names ignore case and surrounding spaces. Grouping affects licensing only. Access stays separate.</p>
      </details>
      {orgs.isPending && <p role="status">Loading organizations…</p>}
      {orgs.isError && (
        <p role="alert">
          {getErrorMessage(orgs.error, 'The organizations did not load.')}{' '}
          <Button size="sm" variant="secondary" onClick={() => void orgs.refetch()}>Try again</Button>
        </p>
      )}
      {rows.length > 0 && (
        <>
          <Input type="search" aria-label="Find organization" placeholder="Find organization"
            value={filter} onChange={e => setFilter(e.target.value)} />
          <datalist id="customer-groups">
            {groups.map(group => <option key={group} value={group} />)}
          </datalist>
          <div className="my-2 max-h-80 overflow-auto divide-y divide-border-subtle">
            {!visible.length && <p className="py-3">No matching organizations</p>}
            {visible.slice(0, SHOWN).map(org => (
              <div key={org.id} className="flex flex-wrap items-center gap-2 py-2 pr-2">
                <span className="min-w-0 flex-[1_1_9rem] [overflow-wrap:anywhere] text-text-primary">{org.name}</span>
                <label className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" aria-label={`Owned by you or affiliates: ${org.name}`}
                    checked={org.own} disabled={save.isPending}
                    onChange={e => update(org.id, { own: e.target.checked })} />
                  Owned
                </label>
                <div className="w-40 max-w-full text-right">
                  {org.own ? null :
                    org.group || editing === org.id ? (
                      <Input autoFocus={editing === org.id && !org.group} aria-label={`Customer group for ${org.name}`} placeholder="Group name"
                        list="customer-groups" maxLength={80} value={org.group ?? ''} disabled={save.isPending}
                        onFocus={() => setEditing(org.id)}
                        onChange={e => update(org.id, { group: e.target.value })} />
                    ) : (
                      <button type="button" className="py-1 text-accent hover:underline"
                        aria-label={`Assign group for ${org.name}`} disabled={save.isPending}
                        onClick={() => setEditing(org.id)}>Assign group</button>
                    )}
                </div>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{visible.length > SHOWN ? `Showing ${SHOWN} of ${visible.length}. Type part of a name to find the others.` : `${visible.length} of ${rows.length} organizations`}</span>
            <Button type="button" size="sm" disabled={!selected || save.isPending || orgs.isError}
              onClick={() => save.mutate(rows)}>{save.isPending ? 'Saving…' : 'Save ownership and groups'}</Button>
          </div>
        </>
      )}
      {save.isError && <p role="alert" className="text-error">{(save.error as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? 'Could not save. Reload and try again.'}</p>}
      {save.isSuccess && !selected && <p role="status">Ownership and groups saved.</p>}
    </div>
  )
}
