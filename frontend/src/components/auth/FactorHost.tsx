import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { runAuthenticator, supportsPasskeys, useFactor } from '@/lib/mfa'

function RecoveryCodes({ codes, done }: { codes: string[]; done: () => void }) {
  const [saved, setSaved] = useState(false)
  function download() {
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([codes.join('\n') + '\n'], { type: 'text/plain' }))
    link.download = 'tod-recovery-codes.txt'
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  return (
    <Dialog open>
      <DialogContent className="[&>button.absolute]:hidden" onEscapeKeyDown={e => e.preventDefault()}
        onPointerDownOutside={e => e.preventDefault()} data-private>
        <DialogHeader>
          <DialogTitle>Save your recovery codes</DialogTitle>
          <DialogDescription>
            If you lose your passkey, use one code to register a replacement.
            Store these separately from your Emergency Kit. TOD shows them only once.
          </DialogDescription>
        </DialogHeader>
        <ul className="rounded-md bg-elevated p-3 space-y-1 font-mono text-center text-xs sm:text-sm select-all">
          {codes.map(code => <li className="break-all" key={code}>{code}</li>)}
        </ul>
        <label className="mt-3 flex gap-2 items-center min-h-11 text-sm">
          <input type="checkbox" checked={saved} onChange={e => setSaved(e.target.checked)} />
          I’ve saved these codes
        </label>
        <DialogFooter>
          <Button type="button" variant="secondary" onClick={download}>Download codes (.txt)</Button>
          <Button type="button" onClick={done} disabled={!saved}>Continue</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function FactorHost() {
  const current = useFactor(state => state.current)
  if (!current) return null
  if (current.codes) return <RecoveryCodes codes={current.codes} done={current.done} />
  return <PasskeyDialog key={current.prompt.challenge_id} />
}

function PasskeyDialog() {
  const current = useFactor(state => state.current)
  const [recovery, setRecovery] = useState(false)
  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [waiting, setWaiting] = useState(false)
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])
  if (!current?.prompt) return null
  const { prompt, done } = current
  const verify = prompt.action === 'verify'
  const replace = prompt.action === 'replace'
  const title = recovery ? 'Recover access' : verify ? 'Confirm it’s you' : replace ? 'Replace your passkeys' : 'Create a passkey'
  const available = supportsPasskeys()

  async function submit() {
    if (recovery) {
      done({ recovery_code: code.trim() })
      return
    }
    if (controller.current) return
    const active = new AbortController()
    controller.current = active
    setWaiting(true)
    setError('')
    try {
      const credential = await runAuthenticator(prompt, active.signal)
      if (!active.signal.aborted) done({ credential, ...(!verify && name.trim() ? { name: name.trim() } : {}) })
    } catch {
      if (!active.signal.aborted) {
        setWaiting(false)
        setError('Passkey verification did not finish. Try again or cancel.')
      }
    } finally {
      controller.current = null
    }
  }

  return (
    <Dialog open onOpenChange={open => { if (!open) done(null) }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {recovery ? 'Enter one unused recovery code. You’ll create a new passkey next.'
              : replace ? 'Creating a new passkey removes your old passkeys, replaces your recovery codes and signs out other sessions.'
              : verify ? 'Use the passkey you registered for this TOD account.'
              : 'Confirm with your screen lock or security key. Keep your Emergency Kit for signing in on new devices.'}
          </DialogDescription>
        </DialogHeader>
        {!available ? (
          <p role="alert" className="text-sm text-error">Open TOD over HTTPS in an up-to-date browser with passkey support.</p>
        ) : (
          <form onSubmit={e => { e.preventDefault(); void submit() }}>
            {recovery ? (
              <div className="space-y-2">
                <Label htmlFor="recover-code">Recovery code</Label>
                <Input id="recover-code" autoComplete="off" required type="password" maxLength={48} value={code}
                  onChange={e => setCode(e.target.value)} className="h-11 text-base font-mono" />
              </div>
            ) : !verify && (
              <div className="space-y-2">
                <Label htmlFor="key-name">Passkey name (optional)</Label>
                <Input id="key-name" value={name} placeholder="Office laptop" maxLength={60} autoComplete="off"
                  onChange={e => setName(e.target.value)} className="h-11 text-base" />
              </div>
            )}
            {error && <p className="mt-2 text-sm text-error" role="alert">{error}</p>}
            <DialogFooter>
              <Button type="button" variant="secondary" onClick={() => done(null)}>Cancel</Button>
              <Button type="submit" disabled={waiting || (recovery && !/^[a-fA-F0-9]{32}$/.test(code.trim().replaceAll('-', '')))}>
                {waiting ? 'Waiting for your device…' : recovery ? 'Check code' : verify ? 'Use passkey' : replace ? 'Replace passkeys' : 'Create passkey'}
              </Button>
            </DialogFooter>
            {prompt.can_recover && (
              <button type="button" disabled={waiting}
                className="block mx-auto mt-3 text-accent text-sm hover:underline min-h-11"
                onClick={() => { setRecovery(!recovery); setCode(''); setError('') }}>
                {recovery ? 'Back to passkey' : 'Use a recovery code'}
              </button>
            )}
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
