/**
 * SRP Upgrade Dialog shown when a legacy bcrypt user logs in and needs
 * to register zero-knowledge SRP credentials.
 *
 * Flow:
 * 1. User sees explanation of what's happening
 * 2. "Create my Secret Key" triggers client-side key generation
 * 3. Emergency Kit dialog shown with Secret Key
 * 4. After acknowledging, registration data is sent to /auth/register-srp
 * 5. completeUpgrade() logs in via SRP
 *
 * The account is enrolled only after the person confirms the key is saved.
 * Leaving earlier changes nothing on the server, so the password still works.
 */

import { useState, useCallback, useRef } from 'react'
import { ShieldCheck, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { getErrorMessage } from '@/lib/errors'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { isAxiosError } from 'axios'
import { performRegistration, type RegistrationResult } from '@/lib/crypto/registration'
import { authApi } from '@/lib/api'
import { EmergencyKitDialog } from './EmergencyKitDialog'

interface SrpUpgradeDialogProps {
  open: boolean
  email: string
  password: string
  onComplete: (secretKey: string, remember: boolean) => Promise<void>
  onCancel: () => void
}

type UpgradeStep = 'explain' | 'generating' | 'emergency-kit' | 'retry'

export function SrpUpgradeDialog({
  open,
  email,
  password,
  onComplete,
  onCancel,
}: SrpUpgradeDialogProps) {
  const [step, setStep] = useState<UpgradeStep>('explain')
  const [secretKey, setSecretKey] = useState('')
  const [rememberDevice, setRememberDevice] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Check if Web Crypto is available (HTTPS or localhost required)
  const cryptoAvailable = typeof crypto !== 'undefined' && !!crypto.subtle

  // Kept in memory only, so a retry enrols the key the person has already saved.
  const registration = useRef<RegistrationResult | null>(null)

  const handleUpgrade = useCallback(async () => {
    setStep('generating')
    setError(null)

    try {
      // Generate all cryptographic material client-side. Nothing is sent yet.
      registration.current = await performRegistration(email, password)
      setSecretKey(registration.current.secretKey)
      setStep('emergency-kit')
    } catch (err) {
      const msg = getErrorMessage(err, 'Security upgrade failed. Please try again.')
      setError(msg)
      setStep('explain')
      toast.error(msg)
    }
  }, [email, password])

  const enrol = useCallback(async () => {
    const result = registration.current
    if (!result) return
    setStep('generating')
    setError(null)
    let enrolled = false
    try {
      // The session behind this dialog may do nothing else, and the server asks
      // for the password again.
      await authApi.registerSRP({
        current_password: password,
        ...result.srpRegistration,
        ...result.keyBundle,
      })
    } catch (err) {
      // "Already enrolled" can be this very key: an earlier attempt may have
      // succeeded behind a lost or failed answer. Signing in with it settles that.
      enrolled = isAxiosError(err) && err.response?.status === 409
      if (!enrolled) {
        setError(
          'Setup was not completed, and your password still works. Try again: the Secret Key you just saved stays the same.',
        )
        setStep('retry')
        return
      }
    }
    try {
      await onComplete(result.secretKey, rememberDevice)
    } catch (err) {
      // Only a refused proof says the saved key is not the account's. A rate limit
      // or a lost connection says nothing about the key.
      const refused = isAxiosError(err) && err.response?.status === 401
      if (enrolled && refused) {
        toast.error(
          'This account already has a Secret Key, and the one you just saved may not be it. Use "Forgot password?" on the sign-in page to reset the account and set it up again.',
          { duration: Infinity },
        )
      } else if (enrolled) {
        toast.error(
          'Sign-in did not complete. Sign in again with your password and the Secret Key you just saved.',
        )
      } else {
        toast.error('Login failed after upgrade. Please try signing in again.')
      }
      onCancel()
    }
  }, [onComplete, onCancel, password, rememberDevice])

  // Emergency Kit sub-dialog
  if (step === 'emergency-kit') {
    return (
      <EmergencyKitDialog
        open={true}
        onClose={() => void enrol()}
        secretKey={secretKey}
        email={email}
      />
    )
  }

  return (
    <Dialog open={open} onOpenChange={() => {}}>
      <DialogContent
        className="max-w-md"
        onPointerDownOutside={(e) => e.preventDefault()}
        onEscapeKeyDown={(e) => e.preventDefault()}
      >
        <DialogHeader>
          <div className="flex items-center gap-3 mb-1">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-accent/10">
              <ShieldCheck className="h-5 w-5 text-accent" />
            </div>
            <DialogTitle className="text-lg">Secure your account</DialogTitle>
          </div>
          <DialogDescription className="text-sm leading-relaxed">
            You do this once. From then on you sign in with your password and a Secret Key,
            and your password never leaves this browser.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 my-4">
          {step === 'generating' ? (
            <div className="flex flex-col items-center gap-3 py-6">
              <Loader2 className="h-8 w-8 animate-spin text-accent" />
              <p className="text-sm text-text-secondary">
                {secretKey ? 'Signing in…' : 'Generating encryption keys…'}
              </p>
              <p className="text-xs text-text-muted">
                This may take a moment.
              </p>
            </div>
          ) : (
            <>
              <div className="rounded-md bg-panel-secondary p-4 text-sm text-text-secondary leading-relaxed space-y-3">
                <p>
                  Next you see your Secret Key and an Emergency Kit to keep it in. Save it: you
                  need it for every new browser, and nobody can look it up for you.
                </p>
                <p>
                  Started this before and did not finish? That Emergency Kit no longer works. Use
                  the new one.
                </p>
              </div>

              {step === 'explain' && (
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={rememberDevice} onChange={e => setRememberDevice(e.target.checked)} />
                  Remember this device
                </label>
              )}
              {!cryptoAvailable && (
                <div className="rounded-md bg-warning/10 border border-warning/30 px-3 py-2">
                  <p className="text-xs text-warning font-medium">Secure connection required</p>
                  <p className="text-xs text-text-secondary mt-1">
                    Encryption features require HTTPS or localhost. Please access the
                    application via a secure connection to finish.
                  </p>
                </div>
              )}

              {error && (
                <div className="rounded-md bg-error/10 border border-error/30 px-3 py-2" role="alert">
                  <p className="text-xs text-error">{error}</p>
                </div>
              )}
            </>
          )}
        </div>

        {step === 'retry' && (
          <div className="flex gap-2">
            <Button variant="outline" className="flex-1" onClick={onCancel}>
              Cancel
            </Button>
            <Button className="flex-1" onClick={() => void enrol()}>
              Try again
            </Button>
          </div>
        )}

        {step === 'explain' && (
          <div className="flex gap-2">
            <Button
              variant="outline"
              className="flex-1"
              onClick={onCancel}
            >
              Cancel
            </Button>
            <Button
              className="flex-1"
              onClick={() => void handleUpgrade()}
              disabled={!cryptoAvailable}
            >
              Create my Secret Key
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
