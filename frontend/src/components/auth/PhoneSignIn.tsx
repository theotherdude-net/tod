import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { keyStore } from '@/lib/crypto/keyStore'
import { getErrorMessage } from '@/lib/errors'

type Owner = { code: string; phone_secret: string }
type Request = { owner: Owner; until: number }
type Status = { state: 'waiting' } | { state: 'approved'; email: string }

const base = '/api/auth/phone/'
const options = { timeout: 10_000 }
const expired = 'This code expired. Show a new code to try again.'

function cancel(owner: Owner) {
  // Local cancellation works offline too. The server enforces the original expiry.
  void api.post(base + 'cancel', owner, options).catch(() => {})
}

export function PhoneSignIn({ back, signedIn }: { back: () => void; signedIn: () => void }) {
  const [request, setRequest] = useState<Request>()
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [remaining, setRemaining] = useState(0)
  const active = useRef<Owner | null>(null)
  const mounted = useRef(false)

  function stop(message = '') {
    if (active.current) cancel(active.current)
    active.current = null
    setRequest(undefined)
    setEmail('')
    setError(message)
  }

  useEffect(() => {
    mounted.current = true
    const leave = () => stop()
    window.addEventListener('pagehide', leave)
    return () => {
      mounted.current = false
      window.removeEventListener('pagehide', leave)
      if (active.current) cancel(active.current)
      active.current = null
    }
  }, [])

  async function showCode() {
    setError('')
    setBusy(true)
    try {
      const began = Date.now()
      const { data } = await api.post<Owner & { expires_in: number }>(base + 'start', undefined, options)
      const owner = { code: data.code, phone_secret: data.phone_secret }
      if (!mounted.current) return cancel(owner)
      active.current = owner
      setRemaining(data.expires_in)
      setRequest({ owner, until: began + data.expires_in * 1000 })
    } catch (e) {
      setError(getErrorMessage(e, 'Unable to start sign-in. Check your connection.'))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (!request || busy) return
    const { until, owner } = request
    let timer: number
    const countdown = window.setInterval(() => {
      const seconds = Math.ceil((until - Date.now()) / 1000)
      if (seconds <= 0) stop(expired)
      else setRemaining(seconds)
    }, 1000)

    // Only one request in flight. Never poll after approval, expiry or cancellation.
    async function check() {
      if (active.current !== owner || Date.now() >= until) return
      if (!document.hidden) {
        try {
          const { data } = await api.post<Status>(base + 'status', owner, options)
          if (active.current !== owner) return
          if (data.state === 'approved') {
            setEmail(data.email)
            return
          }
        } catch (e) {
          if (active.current === owner) stop(getErrorMessage(e, 'Connection interrupted. Show a new code.'))
          return
        }
      }
      timer = window.setTimeout(check, 3000)
    }
    if (!email) timer = window.setTimeout(check, 3000)
    return () => {
      window.clearInterval(countdown)
      window.clearTimeout(timer)
    }
  }, [request, busy, email])

  async function confirm() {
    if (!request || !email || busy) return
    if (Date.now() >= request.until) return stop(expired)
    setBusy(true)
    try {
      await api.post(base + 'finish', request.owner, options)
      active.current = null
      keyStore.clearAll()
      signedIn()
    } catch (e) {
      stop(getErrorMessage(e, 'Unable to confirm sign-in. Reopen TOD to check your session.'))
      setBusy(false)
    }
  }

  return (
    <section className="space-y-4 text-sm" aria-labelledby="desktop-sign-in">
      <h2 id="desktop-sign-in" className="text-lg font-semibold">
        {email ? 'Is this your account?' : 'Sign in with your desktop'}
      </h2>
      {email ? (
        <div role="status" className="space-y-2">
          <p className="font-semibold [overflow-wrap:anywhere]" data-private>{email}</p>
          <p>Continue only if you approved this sign-in on your own desktop.</p>
        </div>
      ) : request ? (
        <div className="space-y-3">
          <p>Enter this code on your desktop under <strong>Settings → Sign in a phone</strong>.</p>
          <p role="status" className="rounded-md bg-elevated py-4 text-center font-mono text-3xl font-semibold tracking-wide" data-private>
            {request.owner.code.slice(0, 4)} {request.owner.code.slice(4)}
          </p>
          <p>Keep this screen open. Never send the code to anyone.</p>
        </div>
      ) : (
        <p>On your signed-in computer, open <strong>Settings → Sign in a phone</strong>. You’ll enter a code from this phone there.</p>
      )}
      {request && <p className="text-text-secondary tabular-nums">Expires in {Math.floor(remaining / 60)}:{String(remaining % 60).padStart(2, '0')}</p>}
      {!request || email ? <p className="text-text-secondary">Your vault stays locked. To unlock encrypted data, sign in with your password and Secret Key.</p> : null}
      {error && <p role="alert" className="text-error">{error}</p>}
      {!request && <Button className="min-h-11 w-full" disabled={busy} onClick={() => void showCode()}>
        {busy ? 'Getting code…' : 'Show code'}
      </Button>}
      {email && <Button className="min-h-11 w-full" disabled={busy} onClick={() => void confirm()}>
        {busy ? 'Signing in…' : 'Sign in on this phone'}
      </Button>}
      <Button className="min-h-11 w-full" variant="secondary" disabled={busy} onClick={() => { stop(); back() }}>
        {request ? 'Cancel' : 'Use password instead'}
      </Button>
    </section>
  )
}
