import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { toast } from '@/components/ui/toast'
import { alertsApi, type ChannelCreateData, type NotificationChannel } from '@/lib/alertsApi'
import { getErrorMessage } from '@/lib/errors'
import { SMTP_PRESETS } from '@/lib/smtpPresets'
import { CHANNEL_KIND } from './channelWords'

type Kind = NotificationChannel['channel_type']

export function ChannelForm({ tenantId, channel, onClose }: { tenantId: string; channel: NotificationChannel | null; onClose: () => void }) {
  const client = useQueryClient()
  const [kind, setKind] = useState<Kind>(channel?.channel_type ?? 'email')
  const [provider, setProvider] = useState('custom')
  const [values, setValues] = useState({
    name: channel?.name ?? '', host: channel?.smtp_host ?? '', port: String(channel?.smtp_port ?? 587), user: channel?.smtp_user ?? '', password: '',
    from: channel?.from_address ?? '', to: channel?.to_address ?? '', webhook: channel?.webhook_url ?? '', slack: channel?.slack_webhook_url ?? '',
  })
  const [tls, setTls] = useState(channel?.smtp_use_tls ?? false)
  const mail = {
    smtp_host: values.host.trim(), smtp_port: Number(values.port), smtp_user: values.user || undefined,
    ...(values.password && { smtp_password: values.password }), smtp_use_tls: tls, to_address: values.to.trim(),
  }
  const save = useMutation({
    mutationFn: async () => {
      const data: ChannelCreateData = {
        name: values.name.trim(), channel_type: kind,
        ...(kind === 'email' ? { ...mail, from_address: values.from.trim() || undefined }
          : kind === 'slack' ? { slack_webhook_url: values.slack.trim() } : { webhook_url: values.webhook.trim() }),
      }
      await (channel ? alertsApi.updateChannel(tenantId, channel.id, data) : alertsApi.createChannel(tenantId, data))
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['notification-channels'] })
      toast({ title: 'Channel saved' })
      onClose()
    },
  })
  const test = useMutation({ mutationFn: () => alertsApi.testSmtp(tenantId, { ...mail, from_address: values.from.trim() || 'alerts@example.com' }) })
  const field = (key: keyof typeof values, label: string, props?: React.ComponentProps<'input'>) => (
    <div>
      <Label htmlFor={'channel-' + key}>{label}</Label>
      <Input id={'channel-' + key} className="mt-2" autoComplete="off" {...props} value={values[key]}
        onChange={e => { setValues({ ...values, [key]: e.target.value }); test.reset() }} />
    </div>
  )
  return (
    <Dialog open onOpenChange={open => !open && !save.isPending && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
        <DialogHeader><DialogTitle>{channel ? 'Edit channel' : 'New channel'}</DialogTitle></DialogHeader>
        <form className="space-y-5 text-sm" onSubmit={e => { e.preventDefault(); save.mutate() }}>
          <div role="group" aria-label="Kind of channel" className="place-tabs !mb-0">
            {(Object.keys(CHANNEL_KIND) as Kind[]).map(k => (
              <button key={k} type="button" aria-pressed={kind === k} onClick={() => setKind(k)}>{CHANNEL_KIND[k]}</button>
            ))}
          </div>
          {field('name', 'Name', { required: true, placeholder: 'On call' })}
          {kind === 'webhook' && field('webhook', 'Webhook address', { type: 'url', required: true, placeholder: 'https://example.com/alerts' })}
          {kind === 'slack' && (
            <>
              {field('slack', 'Slack webhook address', { type: 'url', required: true, placeholder: 'https://hooks.slack.com/services/…' })}
              <p className="text-text-secondary">In Slack, add an Incoming Webhook and paste its address here.</p>
            </>
          )}
          {kind === 'email' && (
            <>
              {field('to', 'Send alerts to', { type: 'email', required: true, placeholder: 'ops@example.com' })}
              <div>
                <Label htmlFor="channel-provider">Mail provider</Label>
                <NativeSelect id="channel-provider" className="mt-2 w-full" value={provider} onChange={e => {
                  const next = SMTP_PRESETS.find(p => p.id === e.target.value)!
                  setProvider(next.id)
                  if (next.host) {
                    setValues({ ...values, host: next.host, port: String(next.port) })
                    setTls(next.useTls)
                  }
                }}>
                  {SMTP_PRESETS.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
                </NativeSelect>
                <p className="mt-2 text-text-secondary">{SMTP_PRESETS.find(p => p.id === provider)?.helpText}</p>
              </div>
              <div className="grid gap-4 sm:grid-cols-[1fr_7rem]">
                {field('host', 'Server', { required: true })}
                {field('port', 'Port', { type: 'number', min: 1, max: 65535, required: true })}
              </div>
              <label className="flex cursor-pointer items-center gap-3">
                <Checkbox checked={tls} onCheckedChange={on => setTls(on === true)} /> TLS from the first byte, as port 465 expects
              </label>
              <div className="grid gap-4 sm:grid-cols-2">
                {field('user', 'Username')}
                {field('password', 'Password', { type: 'password', autoComplete: 'new-password', placeholder: channel?.channel_type === 'email' ? 'Leave empty to keep it' : '' })}
              </div>
              {field('from', 'Send as', { type: 'email', placeholder: 'alerts@example.com' })}
              <div className="flex flex-wrap items-center gap-3">
                <Button type="button" variant="secondary" disabled={test.isPending || !mail.smtp_host || !mail.to_address} onClick={() => test.mutate()}>
                  {test.isPending ? 'Sending…' : 'Send a test'}
                </Button>
                {channel && !values.password && <span className="text-text-muted">Type the password again to test here.</span>}
              </div>
              {test.data && <p role="status" className={test.data.success ? 'text-success' : 'text-error'}>{test.data.message}</p>}
              {test.isError && <p role="alert" className="text-error [overflow-wrap:anywhere]">{getErrorMessage(test.error, 'The test was not sent.')}</p>}
            </>
          )}
          {save.isError && <p role="alert" className="text-error">{getErrorMessage(save.error, 'The channel was not saved.')}</p>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" disabled={save.isPending} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending || !values.name.trim()}>{save.isPending ? 'Saving…' : 'Save'}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
