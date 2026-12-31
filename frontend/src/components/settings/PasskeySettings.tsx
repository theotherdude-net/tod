import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { api } from '@/lib/api'
import { proveAccount } from '@/lib/crypto/accountProof'
import { getErrorMessage } from '@/lib/errors'
import {
  finishVerification, supportsPasskeys, type FactorAction, type FactorSettings,
  type FactorPending, type Policy, type WithCodes,
} from '@/lib/mfa'
import { SettingsRow } from './SettingsParts'

interface Change {
  action: FactorAction
  key_id?: string
  policy?: Policy
}
interface Result extends WithCodes { message: string }

const policies: Record<Policy, string> = {
  optional: 'Optional for everyone',
  privileged: 'Require for administrators and operators',
  everyone: 'Require for everyone',
}

function explanation(info: FactorSettings, change: Change) {
  switch (change.action) {
    case 'add': return 'Confirm your account, then create the passkey. This signs out your other sessions.'
    case 'remove': return info.passkeys.length === 1
      ? 'Removing your last passkey turns off MFA, deletes recovery codes and signs out your other sessions.'
      : 'Removing this passkey signs out your other sessions.'
    case 'codes': return 'Your old codes will stop working. Save the new ones before closing this page.'
    case 'policy': return 'This changes sign-in for your organization. People will follow the new policy at their next sign-in or session refresh.'
  }
}

export function PasskeySettings({ email, remembered }: { email: string; remembered: boolean }) {
  const [open, setOpen] = useState(false)
  const [info, setInfo] = useState<FactorSettings>()
  const [policy, setPolicy] = useState<Policy>('optional')
  const [change, setChange] = useState<Change>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  async function read() {
    setError('')
    setBusy(true)
    setInfo(undefined)
    try {
      const { data } = await api.get<FactorSettings>('/api/auth/mfa', { timeout: 15_000 })
      setInfo(data)
      setPolicy(data.policy)
    } catch (e) {
      setError(getErrorMessage(e, 'Unable to read your passkeys.'))
    } finally {
      setBusy(false)
    }
  }

  function choose(next?: Change) {
    setChange(next)
    setError('')
    setMessage('')
  }

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (!change || busy) return
    setBusy(true)
    setError('')
    try {
      const fields = new FormData(e.currentTarget)
      const proof = await proveAccount(email, String(fields.get('password')), `mfa-${change.action}`, String(fields.get('kit') ?? ''))
      const response = await api.post<FactorPending | Result>('/api/auth/mfa/manage',
        { ...change, reauth_token: proof.token }, { timeout: 15_000 })
      const result = await finishVerification<Result>(response.data)
      setChange(undefined)
      setMessage(result.message)
      await read()
    } catch (e) {
      setError(getErrorMessage(e, 'Unable to confirm the change. Check your passkeys before trying again.'))
    } finally {
      setBusy(false)
    }
  }

  const target = info?.passkeys.find(k => k.id === change?.key_id)
  const locked = info?.required && info.passkeys.length === 1

  return (
    <SettingsRow title="Passkeys" about="Add a second sign-in step with a screen lock or security key.">
      <Button type="button" variant="secondary" disabled={busy} aria-expanded={open} onClick={() => {
        choose()
        if (!open) void read()
        setOpen(!open)
      }}>
        {open ? 'Close passkeys' : 'Manage passkeys'}
      </Button>
      {open && <div className="w-full max-w-lg space-y-4 py-2">
        {message && <p role="status">{message}</p>}
        {!info && (busy ? <p role="status">Checking passkeys…</p>
          : <Button variant="secondary" onClick={() => void read()}>Retry</Button>)}
        {info && (!info.available || !supportsPasskeys() ? (
          <p>Use a recent browser and the configured HTTPS address with a DNS name. Check that every allowed address uses HTTPS.</p>
        ) : change ? (
          <form className="space-y-3" onSubmit={e => void submit(e)}>
            <h3 className="font-semibold [overflow-wrap:anywhere]">
              {target ? 'Remove ' + target.name + '?' : change.action === 'add' ? 'Add a passkey'
                : change.policy ? policies[change.policy] + '?' : 'Replace recovery codes?'}
            </h3>
            <p className="text-text-secondary">{explanation(info, change)}</p>
            <input type="hidden" name="username" autoComplete="username" value={email} />
            <div className="space-y-1.5">
              <Label htmlFor="mfa-password">Current password</Label>
              <Input className="h-11 text-base" type="password" id="mfa-password" required name="password"
                autoComplete="current-password" autoFocus />
            </div>
            {!remembered && <div className="space-y-1.5">
              <Label htmlFor="mfa-kit">Secret Key from your Emergency Kit</Label>
              <Input className="h-11 text-base" type="password" id="mfa-kit" name="kit" autoComplete="off" required />
            </div>}
            <div className="flex flex-wrap gap-2">
              <Button type="submit" disabled={busy} variant={target ? 'destructive' : 'default'}>
                {busy ? 'Verifying…' : change.action === 'add' ? 'Continue'
                  : target ? 'Remove passkey' : change.policy ? 'Apply policy' : 'Replace codes'}
              </Button>
              <Button type="button" disabled={busy} variant="secondary" onClick={() => choose()}>Cancel</Button>
            </div>
          </form>
        ) : (
          <>
            <p className="font-medium">{info.passkeys.length ? 'MFA is on' : 'MFA is off'}</p>
            {info.passkeys.map(key => (
              <div key={key.id} className="flex items-center flex-wrap gap-2">
                <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                  <p>{key.name}</p>
                  <p className="text-text-secondary">Added {new Date(key.created_at).toLocaleDateString()}</p>
                </div>
                <Button type="button" variant="secondary" disabled={locked} aria-label={'Remove ' + key.name}
                  onClick={() => choose({ action: 'remove', key_id: key.id })}>Remove</Button>
              </div>
            ))}
            {locked && <p>Your organization requires MFA. Add another passkey before removing this one.</p>}
            {info.passkeys.length < 5 && <Button type="button" onClick={() => choose({ action: 'add' })}>Add passkey</Button>}
            {info.passkeys.length > 0 && <div className="flex flex-wrap items-center gap-2">
              <p className="flex-1 basis-40">{info.recovery_count} recovery codes left</p>
              <Button variant="secondary" onClick={() => choose({ action: 'codes' })}>Replace codes</Button>
            </div>}
            {info.can_set_policy && <div className="space-y-2 pt-1">
              <Label htmlFor="mfa-policy">Organization MFA policy</Label>
              {info.passkeys.length === 0
                ? <p className="text-text-secondary">Add your own passkey before changing this policy.</p>
                : <p className="text-text-secondary">This applies to members of your organization.</p>}
              <NativeSelect className="w-full h-11 text-base" id="mfa-policy" value={policy}
                disabled={!info.passkeys.length} onChange={e => setPolicy(e.target.value as Policy)}>
                {Object.entries(policies).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </NativeSelect>
              {policy !== info.policy && <Button onClick={() => choose({ action: 'policy', policy })}>Review policy</Button>}
            </div>}
          </>
        ))}
        {error && <p className="text-error" role="alert">{error}</p>}
      </div>}
    </SettingsRow>
  )
}
