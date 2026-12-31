import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { toast } from '@/components/ui/toast'
import { alertsApi, type AlertRule, type AlertRuleCreateData, type NotificationChannel } from '@/lib/alertsApi'
import { deviceGroupsApi, deviceTagsApi, sitesApi } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { CHANNEL_KIND } from './channelWords'
import { isOfflineRule, LINK_START, METRICS, OPERATORS } from './ruleWords'

export function RuleForm({
  onClose,
  tenantId,
  rule,
  channels,
}: {
  onClose: () => void
  tenantId: string
  rule: AlertRule | null
  channels: NotificationChannel[]
}) {
  const queryClient = useQueryClient()
  const isEdit = !!rule
  const offline = isOfflineRule(rule)

  const [name, setName] = useState(rule?.name ?? '')
  const [scope, setScope] = useState(rule?.site_id ? 'site:' + rule.site_id : rule?.tag_id ? 'tag:' + rule.tag_id : rule?.group_id ?? 'all')
  const site = scope.startsWith('site:') ? scope.slice(5) : null
  const tag = scope.startsWith('tag:') ? scope.slice(4) : null
  const target = {site_id: site, tag_id: tag, group_id: scope === 'all' || site || tag ? null : scope}
  const sites = useQuery({queryKey: ['sites', tenantId], queryFn: () => sitesApi.list(tenantId), enabled: !!tenantId})
  const tags = useQuery({queryKey: ['device-tags', tenantId], queryFn: () => deviceTagsApi.list(tenantId), enabled: !!tenantId})
  const groups = useQuery({
    queryKey: ['device-groups', tenantId],
    queryFn: () => deviceGroupsApi.list(tenantId),
    enabled: !!tenantId,
  })
  const [metric, setMetric] = useState(rule?.metric ?? 'cpu_load')
  const [operator, setOperator] = useState(rule?.operator ?? 'gt')
  const [threshold, setThreshold] = useState(String(rule?.threshold ?? 90))
  const [durationPolls, setDurationPolls] = useState(String(rule?.duration_polls ?? 3))
  const [severity, setSeverity] = useState(rule?.severity ?? 'warning')
  const [enabled, setEnabled] = useState(rule?.enabled ?? true)
  const [selectedChannels, setSelectedChannels] = useState<string[]>(rule?.channel_ids ?? [])
  const [refused, setRefused] = useState('')
  const link = metric in LINK_START
  const alwaysTrue = link && threshold !== '' &&
    !(operator === 'gt' ? Number(threshold) >= 0 : operator === 'gte' && Number(threshold) > 0)
  const chooseMetric = (next: string) => {
    setMetric(next)
    const start = LINK_START[next]
    if (!start) return
    setOperator(start[0])
    setThreshold(String(start[1]))
  }
  const sayWhy = (e: unknown) => setRefused(getErrorMessage(e, 'The rule could not be saved. Try again.'))

  const criteria = {metric, operator, threshold:Number(threshold), device_id:rule?.device_id, ...target}
  const preview = useQuery({
    queryKey:['rule-preview',tenantId,criteria],
    queryFn:()=>alertsApi.previewRule(tenantId,criteria),
    enabled:false,
    gcTime:0,
    retry:false,
  })
  const createMutation = useMutation({
    mutationFn: (data: AlertRuleCreateData) => alertsApi.createAlertRule(tenantId, data),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['alert-rules'] })
      toast({ title: 'Alert rule created' })
      onClose()
    },
    onError: sayWhy,
  })

  const updateMutation = useMutation({
    mutationFn: (data: AlertRuleCreateData) =>
      alertsApi.updateAlertRule(tenantId, rule!.id, data),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['alert-rules'] })
      toast({ title: 'Alert rule updated' })
      onClose()
    },
    onError: sayWhy,
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setRefused('')
    const data: AlertRuleCreateData = {
      name,
      metric,
      operator,
      threshold: Number(threshold),
      duration_polls: Number(durationPolls),
      severity,
      enabled,
      channel_ids: selectedChannels,
      device_id: rule?.device_id ?? null,
      ...target,
    }
    if (isEdit) {
      updateMutation.mutate(data)
    } else {
      createMutation.mutate(data)
    }
  }

  const toggleChannel = (id: string) => {
    setSelectedChannels((prev) =>
      prev.includes(id) ? prev.filter((c) => c !== id) : [...prev, id],
    )
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{isEdit ? 'Edit rule' : 'New rule'}</DialogTitle>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-5 text-sm">
          {rule?.device_id ? <p>For one device only.</p> : !rule?.is_default && (
            <div>
              <Label htmlFor="rule-group">Applies to</Label>
              <Select value={scope} onValueChange={setScope}>
                <SelectTrigger id="rule-group" className="mt-2"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">Entire organization</SelectItem>
                  {sites.data?.sites.map(s => <SelectItem key={s.id} value={'site:' + s.id}>Site · {s.name}</SelectItem>)}
                  {tags.data?.map(t => <SelectItem key={t.id} value={'tag:' + t.id}>Tag · {t.name}</SelectItem>)}
                  {groups.data?.map(g=><SelectItem key={g.id} value={g.id}>{g.name} · {g.device_count} devices</SelectItem>)}
                </SelectContent>
              </Select>
              {(sites.isError || tags.isError) && <p role="alert">Some scopes could not be loaded.</p>}
              {groups.isError && <p role="alert">Device groups unavailable. <button type="button" onClick={()=>groups.refetch()}>Retry</button></p>}
            </div>
          )}
          <div>
            <Label htmlFor="rule-name">Name</Label>
            <Input
              id="rule-name"
              className="mt-2"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="High CPU usage"
              required
            />
          </div>

          {offline ? <p className="text-text-secondary">Fires when TOD can no longer reach a device. This rule watches for that alone.</p> : (<>
          <div className="grid grid-cols-2 gap-4">
            {/* A row of its own: the link metric names do not fit a third of the form. */}
            <div className="col-span-2">
              <Label>Metric</Label>
              <Select value={metric} onValueChange={chooseMetric}>
                <SelectTrigger className="mt-2">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {METRICS.map((m) => (
                    <SelectItem key={m.value} value={m.value}>
                      {m.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Operator</Label>
              <Select value={operator} onValueChange={setOperator}>
                <SelectTrigger className="mt-2">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {OPERATORS.filter((o) => !link || o.value in { gt: 1, gte: 1 }).map((o) => (
                    <SelectItem key={o.value} value={o.value}>
                      {o.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label htmlFor="rule-threshold">Threshold</Label>
              <Input
                id="rule-threshold"
                className="mt-2"
                type="number"
                value={threshold}
                onChange={(e) => setThreshold(e.target.value)}
                required
              />
            </div>
          </div>
          {alwaysTrue && <p role="alert" className="text-sm text-error">A healthy link measures zero, so this rule would always be true. Raise the threshold.</p>}

          <div className="grid grid-cols-2 gap-3">
            <div>
              <Label htmlFor="rule-duration">Duration (consecutive checks)</Label>
              <Input
                id="rule-duration"
                className="mt-2"
                type="number"
                min={1}
                value={durationPolls}
                onChange={(e) => setDurationPolls(e.target.value)}
                required
              />
              <p className="mt-2 text-text-muted">
                {link
                  ? 'Alert fires when the 15-minute measure passes the threshold on this many checks in a row.'
                  : <>Alert fires after threshold exceeded for this many poll cycles (~{Number(durationPolls) || 1} min)</>}
              </p>
            </div>
            <div>
              <Label>Severity</Label>
              <Select value={severity} onValueChange={(v) => setSeverity(v as AlertRule['severity'])}>
                <SelectTrigger className="mt-2">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="critical">Critical</SelectItem>
                  <SelectItem value="warning">Warning</SelectItem>
                  <SelectItem value="info">Info</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          {link ? <div className="space-y-2">
            <p>Measured over the last 15 minutes on the worst interface of each device.</p>
            <p>There is no preview for link health rules. The device page shows the values.</p>
          </div> : METRICS.some(m=>m.value===metric) && <div className="space-y-2">
            <Button type="button" variant="secondary" disabled={preview.isFetching || !threshold || !Number.isFinite(Number(threshold))} onClick={()=>preview.refetch()}>Preview matches</Button>
            {preview.isError ? <p role="alert">Preview unavailable. Retry before saving.</p> : preview.data && <p role="status">
              {preview.data.matches} matching the condition · {preview.data.sampled} of {preview.data.total} devices with data.
              {' '}{preview.data.examples.join(', ')}
            </p>}
            <p className="text-text-muted">Latest readings or device snapshots within 10 minutes. Ignores duration, overrides and maintenance. Sends no notifications.</p>
          </div>}
          </>)}
          <fieldset>
            <legend className="font-medium">Tell</legend>
            {!channels.length ? <p className="mt-1 text-text-secondary">There are no channels yet, so alerts show in TOD only.</p> : (
              <>
                {channels.map((ch) => (
                  <label key={ch.id} className="flex cursor-pointer items-center gap-3 py-1.5">
                    <Checkbox checked={selectedChannels.includes(ch.id)} onCheckedChange={() => toggleChannel(ch.id)} />
                    {ch.name} <span className="text-text-muted">{CHANNEL_KIND[ch.channel_type]}</span>
                  </label>
                ))}
                {!selectedChannels.length && (
                  <p className="mt-1 text-text-secondary">{offline ? 'With none chosen, every channel is told.' : 'With none chosen, alerts show in TOD only.'}</p>
                )}
              </>
            )}
          </fieldset>

          <div className="flex items-center gap-2">
            <Checkbox
              checked={enabled}
              onCheckedChange={(v) => setEnabled(!!v)}
              id="rule-enabled"
            />
            <Label htmlFor="rule-enabled">Enabled</Label>
          </div>

          {refused && <p role="alert" className="text-sm text-error">{refused}</p>}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button
              type="submit"
             
              disabled={alwaysTrue || createMutation.isPending || updateMutation.isPending}
            >
              {isEdit ? 'Update' : 'Create'}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
