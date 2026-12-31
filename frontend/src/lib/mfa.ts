import { create } from 'zustand'
import { api } from './api'

export type FactorAction = 'add' | 'remove' | 'policy' | 'codes'
export type Purpose = 'login' | 'phone' | 'change-password' | 'delete-account' | `mfa-${FactorAction}`
export type Policy = 'optional' | 'privileged' | 'everyone'
export interface FactorSettings {
  available: boolean
  phone_origin: string | null
  required: boolean
  policy: Policy
  can_set_policy: boolean
  recovery_count: number
  passkeys: { id: string; name: string; created_at: string }[]
}

export type FactorPrompt = {
  challenge_id: string
  can_recover: boolean
} & (
  | { action: 'verify'; options: PublicKeyCredentialRequestOptionsJSON }
  | { action: 'create' | 'replace'; options: PublicKeyCredentialCreationOptionsJSON }
)

export interface FactorPending {
  mfa: FactorPrompt
}

export interface WithCodes {
  recovery_codes?: string[]
}

type Answer = { credential: PublicKeyCredentialJSON; name?: string } | { recovery_code: string }
type Interaction =
  | { prompt: FactorPrompt; codes?: never; done: (result: Answer | null) => void }
  | { codes: string[]; prompt?: never; done: () => void }

export const useFactor = create<{ current: Interaction | null }>(() => ({ current: null }))

export function supportsPasskeys() {
  return window.isSecureContext && !!navigator.credentials
    && typeof window.PublicKeyCredential?.parseCreationOptionsFromJSON === 'function'
    && typeof window.PublicKeyCredential?.parseRequestOptionsFromJSON === 'function'
    && typeof window.PublicKeyCredential?.prototype.toJSON === 'function'
}

export async function runAuthenticator(prompt: FactorPrompt, signal: AbortSignal) {
  const result = prompt.action === 'verify'
    ? await navigator.credentials.get({ publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(prompt.options), signal })
    : await navigator.credentials.create({ publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(prompt.options), signal })
  if (!(result instanceof PublicKeyCredential) || signal.aborted) throw new Error('Verification canceled.')
  return result.toJSON()
}

// A credential request always starts with an explicit click inside the dialog.
// Neither the prompt nor the recovery codes are persisted to browser storage.
export function askForFactor(prompt: FactorPrompt): Promise<Answer> {
  if (useFactor.getState().current) return Promise.reject(new Error('Finish the open verification first.'))
  return new Promise((resolve, reject) => {
    const expiry = window.setTimeout(() => done(null), 120_000)
    function done(answer: Answer | null) {
      if (useFactor.getState().current?.done !== done) return
      window.clearTimeout(expiry)
      useFactor.setState({ current: null })
      if (answer) resolve(answer)
      else reject(new Error('Verification canceled or expired. Try again.'))
    }
    useFactor.setState({ current: { prompt, done } })
  })
}

export async function finishVerification<T extends WithCodes>(first: T | FactorPending): Promise<T> {
  let result = first
  // Recovery is the only flow with a second ceremony, to register a replacement.
  for (let i = 0; i < 2 && 'mfa' in result; i++) {
    const answer = await askForFactor(result.mfa)
    const body = { challenge_id: result.mfa.challenge_id, ...answer }
    result = (await api.post<T | FactorPending>('/api/auth/mfa/finish', body, { timeout: 15_000 })).data
  }
  if ('mfa' in result) throw new Error('Verification did not finish. Start again.')
  const codes = result.recovery_codes
  if (codes?.length) {
    await new Promise<void>(resolve => {
      function done() {
        if (useFactor.getState().current?.done !== done) return
        useFactor.setState({ current: null })
        resolve()
      }
      useFactor.setState({ current: { codes, done } })
    })
  }
  return result
}
