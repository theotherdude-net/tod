import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { toast } from '@/components/ui/toast'
import { getErrorMessage } from '@/lib/errors'
import { getSMTPSettings, testSMTPSettings, updateSMTPSettings, type SMTPSettings } from '@/lib/settingsApi'
import { SMTP_PRESETS } from '@/lib/smtpPresets'
import { SettingsRow } from './SettingsParts'

/** The mail server of the whole installation. */
export function SystemEmail() {
  const [open, setOpen] = useState(false)
  const smtp = useQuery({ queryKey: ['smtp-settings'], queryFn: getSMTPSettings, retry: false })
  const saved = smtp.data
  return (
    <SettingsRow title="System email" about={
      saved ? (saved.smtp_host
        ? <>TOD sends mail through {saved.smtp_host} as {saved.smtp_from_address}.{saved.source === 'environment' && ' Set in the server’s environment.'}</>
        : 'TOD can’t send mail yet: no mail server is set.')
        : smtp.isError ? <span role="alert" className="text-error">{getErrorMessage(smtp.error, 'The mail setup did not load.')}</span> : 'Loading…'
    }>
      {saved && <Button variant="secondary" onClick={() => setOpen(true)}>Set up email</Button>}
      {smtp.isError && !saved && <Button variant="secondary" onClick={() => void smtp.refetch()}>Try again</Button>}
      {open && saved && <EmailForm saved={saved} onClose={() => setOpen(false)} />}
    </SettingsRow>
  )
}

function EmailForm({ saved, onClose }: { saved: SMTPSettings; onClose: () => void }) {
  const client = useQueryClient()
  const [values, setValues] = useState({
    provider: saved.smtp_provider || 'custom', host: saved.smtp_host ?? '', port: String(saved.smtp_port || 587), user: saved.smtp_user ?? '',
    password: '', from: saved.smtp_from_address ?? '', to: '', tls: saved.smtp_use_tls,
  })
  const set = (part: Partial<typeof values>) => setValues(before => ({ ...before, ...part }))
  const preset = SMTP_PRESETS.find(p => p.id === values.provider)
  const save = useMutation({
    mutationFn: async (test: boolean) => {
      const data = {
        smtp_host: values.host.trim(), smtp_port: Number(values.port), smtp_user: values.user || undefined,
        smtp_password: values.password || undefined, smtp_use_tls: values.tls, smtp_from_address: values.from.trim(),
      }
      if (test) {
        const result = await testSMTPSettings({ ...data, to: values.to.trim() })
        if (!result.success) throw new Error(result.message)
      }
      await updateSMTPSettings({ ...data, smtp_provider: values.provider })
    },
    onSuccess: (_, test) => {
      void client.invalidateQueries({ queryKey: ['smtp-settings'] })
      toast({ title: test ? 'Test sent and email saved' : 'Email saved without a test' })
      onClose()
    },
  })
  const field = (key: 'host' | 'port' | 'user' | 'password' | 'from' | 'to', label: string, props?: React.ComponentProps<'input'>) => (
    <div>
      <Label htmlFor={'smtp-' + key}>{label}</Label>
      <Input id={'smtp-' + key} className="mt-2" autoComplete="off" {...props} value={values[key]} onChange={e => set({ [key]: e.target.value })} />
    </div>
  )
  const ready = !!values.host.trim() && Number(values.port) > 0 && !save.isPending
  return (
    <Dialog open onOpenChange={open => !open && !save.isPending && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
        <DialogHeader><DialogTitle>System email</DialogTitle></DialogHeader>
        <form className="space-y-5 text-sm" onSubmit={e => { e.preventDefault(); save.mutate(true) }}>
          <div>
            <Label htmlFor="smtp-provider">Provider</Label>
            <NativeSelect id="smtp-provider" className="mt-2 w-full" value={values.provider} onChange={e => {
              const next = SMTP_PRESETS.find(p => p.id === e.target.value)!
              set({ provider: next.id, ...(next.host && { host: next.host, port: String(next.port), tls: next.useTls }) })
            }}>
              {SMTP_PRESETS.map(p => <option key={p.id} value={p.id}>{p.label}</option>)}
            </NativeSelect>
            {preset && <p className="mt-2 text-text-secondary">{preset.helpText}</p>}
          </div>
          <div className="grid gap-4 sm:grid-cols-[1fr_7rem]">
            {field('host', 'Server')}
            {field('port', 'Port', { type: 'number', min: 1, max: 65535 })}
          </div>
          <label className="flex cursor-pointer items-center gap-3">
            <Checkbox checked={values.tls} onCheckedChange={on => set({ tls: on === true })} /> TLS from the first byte, as port 465 expects
          </label>
          <div className="grid gap-4 sm:grid-cols-2">
            {field('user', 'Username')}
            {field('password', 'Password', { type: 'password', autoComplete: 'new-password', placeholder: saved.smtp_password_set ? 'Leave empty to keep it' : '' })}
          </div>
          {field('from', 'Send as', { type: 'email', placeholder: 'tod@example.com' })}
          {field('to', 'Send a test to', { type: 'email', placeholder: 'you@example.com' })}
          {save.isError && <p role="alert" className="text-error [overflow-wrap:anywhere]">{getErrorMessage(save.error, 'The email was not saved.')}</p>}
          <div className="flex flex-wrap justify-end gap-2">
            <Button type="button" variant="ghost" disabled={!ready} onClick={() => save.mutate(false)}>Save without testing</Button>
            <Button type="submit" disabled={!ready || !values.to.trim()}>{save.isPending ? 'Working…' : 'Test and save'}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
