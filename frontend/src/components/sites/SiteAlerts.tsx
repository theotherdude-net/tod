import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { confirmAction } from '@/components/ui/confirm-action'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { Severity } from '@/components/ui/severity'
import { toast } from '@/components/ui/toast'
import { alertEventsApi, alertRulesApi, type SiteAlertRuleResponse } from '@/lib/api'
import { canWrite, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { counted, formatDateTime } from '@/lib/utils'

/** What a rule watches for, with its unit, and the sentence a threshold makes of it. */
const KINDS: Record<string, [choice: string, unit: string, sentence: (n: number) => string]> = {
  device_offline_percent: ['Share of devices offline', '%', n => `More than ${n}% of devices offline`],
  device_offline_count: ['Number of devices offline', 'devices', n => `More than ${counted(n, 'device', 'devices')} offline`],
  sector_signal_avg: ['Average signal of a sector', 'dBm', n => `Average signal weaker than ${n} dBm`],
  sector_client_drop: ['Clients lost by a sector', '%', n => `More than ${n}% of clients lost`],
}
// A sector's rules are listed here, and only a site's can be made.
const OFFERED = ['device_offline_percent', 'device_offline_count']
const list = 'divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel'

function RuleDialog({ tenantId, siteId, rule, onClose }: { tenantId: string; siteId: string; rule?: SiteAlertRuleResponse; onClose: () => void }) {
  const client = useQueryClient()
  const [name, setName] = useState(rule?.name ?? '')
  const [kind, setKind] = useState(rule?.rule_type ?? OFFERED[0])
  const [threshold, setThreshold] = useState(rule ? String(rule.threshold_value) : '')
  const [description, setDescription] = useState(rule?.description ?? '')
  const [enabled, setEnabled] = useState(rule?.enabled ?? true)
  const unit = KINDS[kind]?.[1] ?? rule?.threshold_unit ?? ''
  const save = useMutation({
    mutationFn: async () => {
      const data = { name: name.trim(), threshold_value: Number(threshold), threshold_unit: unit, description: description.trim() || undefined, enabled }
      await (rule ? alertRulesApi.update(tenantId, siteId, rule.id, data) : alertRulesApi.create(tenantId, siteId, { ...data, rule_type: kind }))
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['alert-rules', tenantId, siteId] })
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={open => !open && !save.isPending && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader><DialogTitle>{rule ? 'Edit rule' : 'New rule'}</DialogTitle></DialogHeader>
        <form className="space-y-5 text-sm" onSubmit={e => { e.preventDefault(); save.mutate() }}>
          <div>
            <Label htmlFor="site-rule-name">Name</Label>
            <Input id="site-rule-name" className="mt-2" required value={name} onChange={e => setName(e.target.value)} />
          </div>
          {!rule && (
            <div>
              <Label htmlFor="site-rule-kind">Watch for</Label>
              <NativeSelect id="site-rule-kind" className="mt-2 w-full" value={kind} onChange={e => setKind(e.target.value)}>
                {OFFERED.map(k => <option key={k} value={k}>{KINDS[k][0]}</option>)}
              </NativeSelect>
            </div>
          )}
          <div>
            <Label htmlFor="site-rule-threshold">{kind === 'sector_signal_avg' ? 'Weaker than' : 'More than'} ({unit})</Label>
            <Input id="site-rule-threshold" className="mt-2 max-w-32" type="number" step="any" required value={threshold} onChange={e => setThreshold(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="site-rule-description">Notes</Label>
            <Input id="site-rule-description" className="mt-2" value={description} onChange={e => setDescription(e.target.value)} />
          </div>
          <label className="flex cursor-pointer items-center gap-3"><Checkbox checked={enabled} onCheckedChange={on => setEnabled(on === true)} /> On</label>
          {save.isError && <p role="alert" className="text-error">{getErrorMessage(save.error, 'The rule was not saved.')}</p>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" disabled={save.isPending} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending || !name.trim() || !threshold}>{save.isPending ? 'Saving…' : 'Save'}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function NotLoaded({ query, what }: { query: { isError: boolean; error: unknown; refetch: () => unknown }; what: string }) {
  return query.isError ? (
    <p role="alert">
      {getErrorMessage(query.error, `The ${what} did not load.`)}{' '}
      <Button size="sm" variant="secondary" onClick={() => void query.refetch()}>Try again</Button>
    </p>
  ) : <p role="status" className="text-text-secondary">Loading {what}…</p>
}

export function SiteAlerts({ tenantId, siteId }: { tenantId: string; siteId: string }) {
  const { user } = useAuth()
  const client = useQueryClient()
  const writable = canWrite(user)
  const [form, setForm] = useState<SiteAlertRuleResponse | 'new' | null>(null)
  const [state, setState] = useState('')
  const rules = useQuery({ queryKey: ['alert-rules', tenantId, siteId], queryFn: () => alertRulesApi.list(tenantId, siteId), retry: false })
  const events = useQuery({
    queryKey: ['alert-events', tenantId, siteId, state],
    queryFn: () => alertEventsApi.list(tenantId, siteId, state || undefined),
    refetchInterval: 60000,
    retry: false,
  })
  const change = useMutation({
    mutationFn: async (run: () => Promise<unknown>) => { await run() },
    onSuccess: () => {
      for (const key of [['alert-rules', tenantId, siteId], ['alert-events', tenantId, siteId], ['alert-event-count']]) void client.invalidateQueries({ queryKey: key })
    },
    onError: err => toast({ title: 'That did not go through', description: getErrorMessage(err), variant: 'destructive' }),
  })
  return (
    <div className="text-sm">
      <section aria-labelledby="site-events">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 id="site-events" className="text-base font-semibold">Alerts</h2>
          <NativeSelect aria-label="Show" value={state} onChange={e => setState(e.target.value)}>
            <option value="">All alerts</option>
            <option value="active">Active</option>
            <option value="resolved">Resolved</option>
          </NativeSelect>
        </div>
        {!events.data ? <NotLoaded query={events} what="alerts" /> : !events.data.items.length ? <p className="text-text-secondary">No {state && state + ' '}alerts for this site.</p> : (
          <ul className={list}>
            {events.data.items.map(e => (
              <li key={e.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-6 py-3">
                <Severity value={e.severity} />
                <span className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
                  {e.message}
                  {e.state === 'active' && e.consecutive_hits < 2 && <span className="block text-text-muted">Seen once. The next check confirms it.</span>}
                </span>
                <span className="text-text-muted">{formatDateTime(e.triggered_at)}{e.resolved_at && `, resolved ${formatDateTime(e.resolved_at)}`}</span>
                {writable && e.state === 'active' && (
                  <Button size="sm" variant="secondary" disabled={change.isPending} onClick={() => change.mutate(() => alertEventsApi.resolve(tenantId, e.id))}>Resolve</Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="mt-8" aria-labelledby="site-rules">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 id="site-rules" className="text-base font-semibold">Rules for this site</h2>
          {writable && <Button variant="secondary" onClick={() => setForm('new')}>New rule</Button>}
        </div>
        <p className="mb-3 text-text-secondary">These alerts show here and are not sent to channels.</p>
        {!rules.data ? <NotLoaded query={rules} what="rules" /> : !rules.data.items.length ? <p className="text-text-secondary">No rules of its own. The organization’s alert rules still apply.</p> : (
          <ul className={list}>
            {rules.data.items.map(r => (
              <li key={r.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3">
                <span className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
                  <span className="font-medium">{r.name}</span>
                  <span className="block text-text-secondary">{KINDS[r.rule_type]?.[2](r.threshold_value) ?? `${r.threshold_value} ${r.threshold_unit}`}</span>
                </span>
                {!r.enabled && <span className="text-text-muted">Off</span>}
                {writable && (
                  <>
                    <Button size="sm" variant="ghost" aria-label={'Edit ' + r.name} onClick={() => setForm(r)}>Edit</Button>
                    <Button size="sm" variant="ghost" aria-label={'Delete ' + r.name} disabled={change.isPending} onClick={async () => {
                      if (await confirmAction('Delete this rule? This can’t be undone.', r.name)) change.mutate(() => alertRulesApi.delete(tenantId, siteId, r.id))
                    }}>Delete</Button>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      {form && <RuleDialog tenantId={tenantId} siteId={siteId} rule={form === 'new' ? undefined : form} onClose={() => setForm(null)} />}
    </div>
  )
}
