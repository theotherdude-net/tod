import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { PageHeader } from '@/components/ui/page-header'
import { Severity } from '@/components/ui/severity'
import { toast } from '@/components/ui/toast'
import { alertsApi, type AlertRule, type NotificationChannel } from '@/lib/alertsApi'
import { sitesApi } from '@/lib/api'
import { canWrite, isSuperAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { useUIStore } from '@/lib/store'
import { cn } from '@/lib/utils'
import { ChannelForm } from './ChannelForm'
import { CHANNEL_KIND, sendsTo } from './channelWords'
import { RuleForm } from './RuleForm'
import { conditionOf, isOfflineRule } from './ruleWords'

export function AlertRulesPage() {
  const { user } = useAuth()
  const selected = useUIStore(s => s.selectedTenantId)
  const tenantId = isSuperAdmin(user) ? selected : user?.tenant_id
  return (
    <>
      <PageHeader>Alert rules</PageHeader>
      <p className="mt-2 text-text-secondary">
        {tenantId ? 'What TOD watches for, and who it tells.' : 'Select an organization in the header to manage rules and notification channels.'}
      </p>
      {tenantId && <OrganizationRules key={tenantId} tenantId={tenantId} />}
    </>
  )
}

function Switch({ on, label, disabled, onChange }: { on: boolean; label: string; disabled: boolean; onChange: () => void }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={onChange}
      className={cn('relative h-6 w-10 shrink-0 rounded-full disabled:opacity-60', on ? 'bg-success' : 'bg-border-default')}>
      <span className={cn('absolute top-0.5 size-5 rounded-full bg-white shadow', on ? 'left-[1.125rem]' : 'left-0.5')} />
    </button>
  )
}

/** What a list shows until it has something to list. */
function Waiting({ query, what }: { query: { isError: boolean; error: unknown; refetch: () => unknown }; what: string }) {
  return query.isError ? (
    <p role="alert">
      {getErrorMessage(query.error, `The ${what} did not load.`)}{' '}
      <Button size="sm" variant="secondary" onClick={() => void query.refetch()}>Try again</Button>
    </p>
  ) : <p role="status" className="text-text-secondary">Loading {what}…</p>
}

const list = 'divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel'

function OrganizationRules({ tenantId }: { tenantId: string }) {
  const { user } = useAuth()
  const client = useQueryClient()
  const writable = canWrite(user)
  const [rule, setRule] = useState<AlertRule | 'new' | null>(null)
  const [channel, setChannel] = useState<NotificationChannel | 'new' | null>(null)
  const rules = useQuery({ queryKey: ['alert-rules', tenantId], queryFn: () => alertsApi.getAlertRules(tenantId), retry: false })
  const channels = useQuery({ queryKey: ['notification-channels', tenantId], queryFn: () => alertsApi.getNotificationChannels(tenantId), retry: false })
  const sites = useQuery({
    queryKey: ['sites', tenantId],
    queryFn: () => sitesApi.list(tenantId),
    enabled: !!rules.data?.some(r => r.site_id),
  })
  const change = useMutation({
    mutationFn: async ({ run }: { run: () => Promise<unknown>; done?: string }) => { await run() },
    onSuccess: (_, { done }) => {
      if (done) toast({ title: done })
      for (const key of ['alert-rules', 'notification-channels']) void client.invalidateQueries({ queryKey: [key] })
    },
    onError: err => toast({ title: 'That did not go through', description: getErrorMessage(err), variant: 'destructive' }),
  })
  const test = useMutation({ mutationFn: (ch: NotificationChannel) => alertsApi.testChannel(tenantId, ch.id) })

  const known = channels.data ?? []
  const tells = (r: AlertRule) => {
    if (!channels.data) return ''
    const names = known.filter(c => r.channel_ids.includes(c.id)).map(c => c.name)
    if (names.length) return 'Tells ' + names.join(', ')
    return isOfflineRule(r) && known.length ? 'Tells every channel' : 'Shown in TOD only'
  }
  const covers = (r: AlertRule) => r.device_id ? 'One device'
    : r.site_id ? sites.data?.sites.find(s => s.id === r.site_id)?.name ?? 'One site'
      : r.tag_id ? 'Devices with a tag' : r.group_id ? 'A device group' : 'Every device'

  return (
    <>
      <section className="mt-6 text-sm" aria-labelledby="rules">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 id="rules" className="text-base font-semibold">Rules</h2>
          {writable && <Button onClick={() => setRule('new')}>Add Rule</Button>}
        </div>
        {!rules.data ? <Waiting query={rules} what="rules" /> : !rules.data.length ? <p className="text-text-secondary">No rules yet, so nothing raises an alert.</p> : (
          <ul className={list}>
            {rules.data.map(r => (
              <li key={r.id}>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3.5">
                  <Severity value={r.severity} />
                  <span className={cn('min-w-0 flex-1 basis-64 [overflow-wrap:anywhere]', !r.enabled && 'text-text-muted')}>
                    <span className="font-medium">{r.name}</span>{' '}
                    {r.is_default && <span className="text-text-muted">(default)</span>}
                    <span className="block text-text-secondary">{conditionOf(r)}</span>
                    <span className="block text-text-muted">{covers(r)}. {tells(r)}</span>
                  </span>
                  {writable && <Button size="sm" variant="ghost" aria-label={'Edit ' + r.name} onClick={() => setRule(r)}>Edit</Button>}
                  {writable && !r.is_default && (
                    <Button size="sm" variant="ghost" aria-label={'Delete ' + r.name} disabled={change.isPending} onClick={async () => {
                      if (await confirmAction('Delete this rule? This can’t be undone.', r.name)) change.mutate({ run: () => alertsApi.deleteAlertRule(tenantId, r.id), done: 'Rule deleted' })
                    }}>Delete</Button>
                  )}
                  <Switch on={r.enabled} label={'Enable ' + r.name} disabled={!writable || change.isPending}
                    onChange={() => change.mutate({ run: () => alertsApi.toggleAlertRule(tenantId, r.id) })} />
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="mt-10 text-sm" aria-labelledby="channels">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 id="channels" className="text-base font-semibold">Channels</h2>
          {writable && <Button variant="secondary" onClick={() => setChannel('new')}>Add Channel</Button>}
        </div>
        {!channels.data ? <Waiting query={channels} what="channels" /> : !known.length ? (
          <p className="text-text-secondary">No channels yet, so alerts show in TOD only. A channel is an email address, a webhook or Slack.</p>
        ) : (
          <ul className={list}>
            {known.map(c => {
              const used = rules.data?.filter(r => r.channel_ids.includes(c.id)).map(r => r.name) ?? []
              const tested = test.variables?.id === c.id
              return (
                <li key={c.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3.5">
                  <span className="min-w-0 flex-1 basis-64 [overflow-wrap:anywhere]">
                    <span className="font-medium">{c.name}</span>
                    <span className="block text-text-secondary">{CHANNEL_KIND[c.channel_type]} to {sendsTo(c)}</span>
                  </span>
                  {writable && (
                    <>
                      <Button size="sm" variant="secondary" aria-label={'Test ' + c.name} disabled={test.isPending} onClick={() => test.mutate(c)}>
                        {tested && test.isPending ? 'Sending…' : 'Test'}
                      </Button>
                      <Button size="sm" variant="ghost" aria-label={'Edit ' + c.name} onClick={() => setChannel(c)}>Edit</Button>
                      <Button size="sm" variant="ghost" aria-label={'Delete ' + c.name} disabled={change.isPending} onClick={async () => {
                        const loss = used.length ? ` These rules will no longer tell it: ${used.join(', ')}.` : ''
                        if (await confirmAction('Delete this channel? This can’t be undone.' + loss, c.name)) change.mutate({ run: () => alertsApi.deleteChannel(tenantId, c.id), done: 'Channel deleted' })
                      }}>Delete</Button>
                    </>
                  )}
                  {tested && test.isSuccess && <p role="status" className="w-full text-success">The test was sent.</p>}
                  {tested && test.isError && <p role="alert" className="w-full text-error">{getErrorMessage(test.error, 'The test was not sent.')}</p>}
                </li>
              )
            })}
          </ul>
        )}
      </section>

      {rule && <RuleForm tenantId={tenantId} rule={rule === 'new' ? null : rule} channels={known} onClose={() => setRule(null)} />}
      {channel && <ChannelForm tenantId={tenantId} channel={channel === 'new' ? null : channel} onClose={() => setChannel(null)} />}
    </>
  )
}
