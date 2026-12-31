import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { RugLogo } from '@/components/brand/RugLogo'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { PageHeader } from '@/components/ui/page-header'
import { isSuperAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { activateLicense, getLicenseStatus, removeLicense } from '@/lib/settingsApi'
import { APP_VERSION, RELEASE_DATE } from '@/lib/version'
import { AnsiNfoModal } from './AnsiNfoModal'
import { LicenseSummary, OwnOrganizations } from './LicenseSummary'

const card = 'rounded-lg border border-border bg-panel px-6 py-5'

export function AboutPage() {
  const { user } = useAuth()
  const client = useQueryClient()
  const root = isSuperAdmin(user)
  const [artwork, setArtwork] = useState(false)
  const [key, setKey] = useState('')
  const license = useQuery({ queryKey: ['license-status'], queryFn: getLicenseStatus, retry: false })
  const done = () => {
    setKey('')
    void client.invalidateQueries({ queryKey: ['license-status'] })
  }
  const activate = useMutation({ mutationFn: (value: string) => activateLicense(value), onSuccess: done })
  const remove = useMutation({ mutationFn: () => removeLicense(), onSuccess: done })
  const busy = activate.isPending || remove.isPending
  const stored = license.data && (license.data.licensee || license.data.key_invalid)
  return (
    <>
      <PageHeader>About</PageHeader>
      <div className="mt-3 flex flex-wrap items-center gap-3 text-text-secondary">
        <RugLogo size={36} className="text-accent" />
        <span>The Other Dude</span>
        <button type="button" onClick={() => setArtwork(true)} aria-label={`Show ANSI artwork for ${APP_VERSION}`} className="hover:text-text-primary hover:underline">
          {APP_VERSION}, released {RELEASE_DATE}
        </button>
      </div>
      <div className="mt-8 space-y-8 text-sm">
        <section aria-labelledby="license" className={card}>
          <h2 id="license" className="mb-3 text-base font-semibold">License</h2>
          {license.isError && (
            <p role="alert">
              {getErrorMessage(license.error, 'The license did not load.')}{' '}
              <Button size="sm" variant="secondary" onClick={() => void license.refetch()}>Try again</Button>
            </p>
          )}
          {license.isPending && <p role="status" className="text-text-secondary">Loading…</p>}
          {license.data && <LicenseSummary license={license.data} showWarnings={root} />}
          {license.data && root && (
            <form className="mt-5" onSubmit={e => { e.preventDefault(); activate.mutate(key.trim()) }}>
              <Label htmlFor="license-key">{stored ? 'Replace license key' : 'Enter license key'}</Label>
              <div className="mt-2 flex flex-wrap gap-2">
                <Input id="license-key" className="min-w-0 max-w-lg flex-1 basis-56" placeholder="TOD1-…" spellCheck={false} autoComplete="off"
                  value={key} onChange={e => { setKey(e.target.value); activate.reset() }} />
                <Button type="submit" disabled={!key.trim() || busy}>{activate.isPending ? 'Checking…' : 'Activate'}</Button>
                {stored && (
                  <Button type="button" variant="ghost" disabled={busy} onClick={async () => {
                    if (await confirmAction('Remove the license key? Community limits are shown afterwards. Monitoring continues. Keep the key to enter it again.', undefined, 'Remove'))
                      remove.mutate()
                  }}>Remove license key</Button>
                )}
              </div>
              <p className="mt-2 text-text-secondary">Checked on your own TOD server. Nothing is sent anywhere.</p>
              {activate.isError && <p role="alert" className="mt-2 text-error">{getErrorMessage(activate.error, 'That key could not be verified.')}</p>}
              {remove.isError && <p role="alert" className="mt-2 text-error">{getErrorMessage(remove.error, 'The key was not removed.')}</p>}
            </form>
          )}
        </section>
        {license.data && root && <section className={card}><OwnOrganizations /></section>}
        <p className="text-text-muted">Not affiliated with or endorsed by MikroTik (SIA Mikrotikls).</p>
      </div>
      <AnsiNfoModal open={artwork} onOpenChange={setArtwork} />
    </>
  )
}
