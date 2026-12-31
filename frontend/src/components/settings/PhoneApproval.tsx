import { useEffect, useState, type FormEvent } from 'react'
import { QRCodeSVG } from 'qrcode.react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { api } from '@/lib/api'
import { proveAccount } from '@/lib/crypto/accountProof'
import { getErrorMessage } from '@/lib/errors'
import { askForFactor, supportsPasskeys, type FactorPending, type FactorSettings } from '@/lib/mfa'

interface Account {
  id: string
  email: string
  remembered: boolean
  close?: () => void
}

const options = { timeout: 15_000 }
const endpoint = '/api/auth/phone/approve'

export default function PhoneApproval({ id, email, remembered, close }: Account) {
  const [passkey, setPasskey] = useState<boolean>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [approved, setApproved] = useState(false)

  useEffect(() => {
    let active = true
    void api.get<FactorSettings>('/api/auth/mfa', options).then(({ data }) => {
      if (!active) return
      if (data.phone_origin !== window.location.origin) {
        setError('Open TOD at its configured HTTPS sign-in address to connect a phone.')
      } else if (data.passkeys.length && (!data.available || !supportsPasskeys())) {
        setError('Open TOD in a browser that can use your passkey.')
      } else if (!data.passkeys.length && data.required) {
        setError('Sign in again to register the passkey your organization requires.')
      } else {
        setPasskey(data.passkeys.length > 0)
      }
    }).catch(e => {
      if (active) setError(getErrorMessage(e, 'Unable to check your account. Reopen phone sign-in to retry.'))
    })
    return () => { active = false }
  }, [])

  async function approve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || passkey === undefined) return
    const form = event.currentTarget
    const fields = new FormData(form)
    const code = String(fields.get('code')).replace(/[ -]/g, '').toUpperCase()
    if (!/^[A-HJ-NP-Z2-9]{8}$/.test(code)) {
      setError('Enter all eight characters shown on your phone.')
      return
    }
    const request = { account_id: id, code }
    setBusy(true)
    setError('')
    try {
      if (passkey) {
        const { data } = await api.post<FactorPending>(endpoint, request, options)
        const answer = await askForFactor(data.mfa)
        await api.post(endpoint, { ...request, answer: { challenge_id: data.mfa.challenge_id, ...answer } }, options)
      } else {
        const proof = await proveAccount(email, String(fields.get('password')), 'phone', String(fields.get('kit') ?? ''))
        await api.post(endpoint, { ...request, reauth_token: proof.token }, options)
      }
      setApproved(true)
    } catch (e) {
      form.reset()
      setError(getErrorMessage(e, 'Unable to approve sign-in. Check your phone and try again.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="w-full space-y-3 py-2">
      {approved ? <p role="status">Approved. Check your account on your phone and tap <strong>Sign in on this phone</strong>.</p>
        : passkey === undefined ? !error && <p role="status">Checking your account…</p> : (
          <div className="flex flex-wrap gap-x-8 gap-y-4">
            <div className="w-full max-w-60 space-y-2">
              <p className="font-medium">1. Scan with your phone</p>
              <QRCodeSVG value={window.location.origin + '/login?phone=1'} size={184}
                className="h-auto max-w-full rounded" marginSize={4} level="M"
                title="Open phone sign-in at this TOD address" />
              <p>Tap <strong>Show code</strong>. If TOD is already on your home screen, open it and choose <strong>Use desktop</strong>.</p>
            </div>
            <form className="min-w-0 max-w-sm flex-1 basis-64 space-y-3" onSubmit={e => void approve(e)}>
              <p className="font-medium">2. Approve your phone</p>
              <p className="[overflow-wrap:anywhere]">Use only a code you see on your own phone. It will sign in as <strong>{email}</strong>.</p>
              <div className="space-y-1.5">
                <Label htmlFor="phone-code">Code on your phone</Label>
                <Input className="h-11 font-mono text-base uppercase tracking-wider" name="code" id="phone-code"
                  disabled={busy} required autoComplete="off" autoCapitalize="characters" spellCheck={false} maxLength={12} data-private />
              </div>
              {passkey ? <p>Confirm with your passkey when prompted.</p> : <>
                <input type="hidden" name="username" autoComplete="username" value={email} />
                <div className="space-y-1.5">
                  <Label htmlFor="phone-password">Current password</Label>
                  <Input className="h-11 text-base" id="phone-password" type="password" autoComplete="current-password"
                    disabled={busy} name="password" required />
                </div>
                {!remembered && <div className="space-y-1.5">
                  <Label htmlFor="phone-kit">Secret Key from your Emergency Kit</Label>
                  <Input className="h-11 text-base" id="phone-kit" type="password" autoComplete="off"
                    disabled={busy} name="kit" required />
                </div>}
              </>}
              <Button className="min-h-11" type="submit" disabled={busy}>{busy ? 'Checking…' : 'Approve sign-in'}</Button>
            </form>
          </div>
        )}
      {error && <p className="text-error" role="alert">{error}</p>}
      {close && <Button type="button" variant="secondary" disabled={busy} onClick={close}>{approved ? 'Done' : 'Close phone sign-in'}</Button>}
    </div>
  )
}
