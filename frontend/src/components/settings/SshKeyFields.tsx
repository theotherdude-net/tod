import { useId, useState } from 'react'
import type { CredentialProfileCreate } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const MAX_KEY_BYTES = 64 * 1024
const TOO_LARGE = 'Choose a private key of 64 KiB or less.'
const PUBLIC_KEY = 'This is a public key. Choose the matching private key.'

interface Props {
  form: CredentialProfileCreate
  update: (values: Partial<CredentialProfileCreate>) => void
}

export function SshKeyFields({ form, update }: Props) {
  const id = useId()
  const [paste, setPaste] = useState(false)
  const [error, setError] = useState('')
  const fallback = form.password !== undefined

  function acceptKey(text: string) {
    let problem = ''
    if (text.length > MAX_KEY_BYTES || new TextEncoder().encode(text).length > MAX_KEY_BYTES) {
      problem = TOO_LARGE
    } else if (/^(ssh-|ecdsa-|sk-)/.test(text.trimStart())) {
      problem = PUBLIC_KEY
    }
    setError(problem)
    update({ private_key: problem ? undefined : text })
  }

  function chooseFile(input: HTMLInputElement) {
    const file = input.files?.[0]
    update({ private_key: undefined })
    setError('')
    if (!file) return
    if (/\.pub$/i.test(file.name)) return setError(PUBLIC_KEY)
    if (file.size > MAX_KEY_BYTES) return setError(TOO_LARGE)
    const reader = new FileReader()
    // A new selection, changing the credential type or closing the dialog
    // must discard a late result from this read.
    const current = () => input.isConnected && input.files?.[0] === file
    reader.onload = () => {
      if (!current()) return
      const text = String(reader.result)
      if (!text.trim()) return setError('The key file is empty.')
      acceptKey(text)
    }
    reader.onerror = () => {
      if (current()) setError('Cannot read this file. Choose it again or paste the key.')
    }
    reader.readAsText(file)
  }

  return (
    <>
      <div className="space-y-1">
        <Label htmlFor={id + '-user'} className="text-xs">
          SSH username
        </Label>
        <Input
          id={id + '-user'}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          value={form.username ?? ''}
          onChange={(e) => update({ username: e.target.value })}
        />
        <p className="text-xs text-text-secondary">
          Install the matching public key for this user on the router first.
        </p>
      </div>
      <div className="space-y-1">
        <div className="flex flex-wrap items-center justify-between gap-1">
          <Label htmlFor={id + '-key'} className="text-xs">
            {paste ? 'Private key' : 'Private key file'}
          </Label>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setPaste(!paste)
              setError('')
              update({ private_key: undefined })
            }}
          >
            {paste ? 'Choose a file' : 'Paste private key'}
          </Button>
        </div>
        {paste ? (
          <textarea
            id={id + '-key'}
            rows={4}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            placeholder="Include the first and last lines of the key."
            className="block w-full rounded border border-border-default bg-panel p-2 font-mono text-xs focus-visible:outline-accent"
            value={form.private_key ?? ''}
            onChange={(e) => acceptKey(e.target.value)}
          />
        ) : (
          <Input
            type="file"
            id={id + '-key'}
            className="h-auto min-w-0 text-xs"
            onChange={(e) => chooseFile(e.currentTarget)}
          />
        )}
        {error ? (
          <p role="alert" className="text-sm text-error">
            {error}
          </p>
        ) : (
          <p className="text-xs text-text-secondary">OpenSSH private key, up to 64 KiB.</p>
        )}
      </div>
      <div className="space-y-1">
        <Label htmlFor={id + '-phrase'} className="text-xs">
          Key passphrase (optional)
        </Label>
        <Input
          id={id + '-phrase'}
          type="password"
          autoComplete="new-password"
          value={form.key_passphrase ?? ''}
          onChange={(e) => update({ key_passphrase: e.target.value })}
        />
        <p className="text-xs text-text-secondary">
          TOD uses the passphrase once to unlock the key, then discards it.
        </p>
      </div>
      <div className="space-y-2">
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={fallback}
            onChange={(e) => update({ password: e.target.checked ? '' : undefined })}
          />
          Use a fallback password
        </label>
        {fallback && (
          <div className="space-y-1">
            <Label htmlFor={id + '-password'} className="text-xs">
              Fallback password
            </Label>
            <Input
              id={id + '-password'}
              type="password"
              autoComplete="new-password"
              value={form.password}
              onChange={(e) => update({ password: e.target.value })}
            />
            <p className="text-xs text-text-secondary">
              Only for this SSH user. The router must allow password login.
            </p>
          </div>
        )}
      </div>
    </>
  )
}
