import { lazy, Suspense, useEffect, useState } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { PageHeader } from '@/components/ui/page-header'
import { authApi } from '@/lib/api'
import { isSuperAdmin, isTenantAdmin, useAuth } from '@/lib/auth'
import { proveAccount } from '@/lib/crypto/accountProof'
import { keyStore } from '@/lib/crypto/keyStore'
import { getErrorMessage } from '@/lib/errors'
import { clearWinboxSessions } from '@/lib/settingsApi'
import { counted } from '@/lib/utils'
import { APP_VERSION } from '@/lib/version'
import { SettingsGroup, SettingsLink, SettingsRow } from './SettingsParts'
import { HttpsStatus } from './HttpsStatus'
import { SystemEmail } from './SystemEmail'
import { TerminalKeys } from './TerminalKeys'
import { InstallHelp } from '@/components/auth/InstallHelp'
import { PasskeySettings } from './PasskeySettings'

const PhoneApproval = lazy(() => import('./PhoneApproval'))

// Keep the password strength dictionaries out of ordinary Settings visits.
const ChangePasswordForm = lazy(async () => ({
  default: (await import('./ChangePasswordForm')).ChangePasswordForm,
}))

const MAY: Record<string, string> = {
  super_admin: 'Super administrator. You can do everything, in every organization.',
  tenant_admin: 'Administrator. You can do everything in your organization.',
  operator: 'Operator. You can change devices but not delete them.',
  viewer: 'Viewer. You can look at devices but not change them.',
}

export function SettingsPage() {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const [phone, setPhone] = useState(false)
  const [changePassword, setChangePassword] = useState(false)
  const [showDeleteDialog, setShowDeleteDialog] = useState(false)
  const [deleteConfirmation, setDeleteConfirmation] = useState('')
  const [rememberedEmail, setRememberedEmail] = useState<string | null>(null)
  const [accountSecretKey, setAccountSecretKey] = useState('')
  const remembered = !!user && rememberedEmail === user.email
  useEffect(() => {
    let active = true
    if (user?.auth_version === 2) {
      void keyStore.hasSecretKey(user.email).then(saved => {
        if (active) setRememberedEmail(saved ? user.email : null)
      }).catch(() => { if (active) setRememberedEmail(null) })
    }
    return () => { active = false }
  }, [user?.email, user?.auth_version])

  const forgetDevice = async () => {
    if (!user) return
    try {
      await keyStore.deleteSecretKey(user.email)
      setRememberedEmail(null)
      toast.success('Device forgotten. Use your Emergency Kit for your next sign-in.')
    } catch { toast.error('Unable to remove the saved Secret Key from this browser.') }
  }

  const [accountPassword, setAccountPassword] = useState('')
  const [isDeleting, setIsDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState('')
  const [isExporting, setIsExporting] = useState(false)

  const handleExportData = async () => {
    setIsExporting(true)
    try {
      await authApi.exportMyData()
      toast.success('Your data was downloaded')
    } catch (err) {
      toast.error(getErrorMessage(err, 'Your data did not download. Try again.'))
    } finally {
      setIsExporting(false)
    }
  }

  const handleDeleteAccount = async () => {
    if (deleteConfirmation !== 'DELETE' || !user || !accountPassword) return
    setIsDeleting(true)
    setDeleteError('')
    try {
      const proof = user.auth_version === 2
        ? { reauth_token: (await proveAccount(user.email, accountPassword, 'delete-account', accountSecretKey)).token }
        : { current_password: accountPassword }
      await authApi.deleteMyAccount('DELETE', proof)
      toast.success('Account deleted successfully')
      await logout()
      navigate({ to: '/login' })
    } catch (err) {
      setDeleteError(getErrorMessage(err, 'Your account was not deleted.'))
    } finally {
      setIsDeleting(false)
    }
  }

  const closeDelete = () => {
    setShowDeleteDialog(false)
    setDeleteConfirmation('')
    setAccountPassword('')
    setAccountSecretKey('')
    setDeleteError('')
  }
  const clearSessions = async () => {
    if (!await confirmAction('Clear WinBox sessions and rate limits for the entire installation?', undefined, 'Clear sessions')) return
    try {
      const { deleted } = await clearWinboxSessions()
      toast.success(counted(deleted, 'record', 'records') + ' cleared')
    } catch (err) {
      toast.error(getErrorMessage(err, 'The sessions were not cleared.'))
    }
  }

  return (
    <>
      <PageHeader>Settings</PageHeader>

      <SettingsGroup title="Your account">
        <SettingsRow title={user?.email} about={MAY[user?.role ?? ''] ?? 'You can look at devices but not change them.'} />
        {user?.tenant_id && <SettingsRow title="Organization ID" about={<span className="font-mono text-xs">{user.tenant_id}</span>} />}
        <SettingsRow title="Password" about={remembered ? 'This browser remembers your Secret Key.' : undefined}>
          {remembered && <Button type="button" variant="secondary" onClick={() => void forgetDevice()}>Forget this device</Button>}
          {!changePassword && <Button type="button" variant="secondary" onClick={() => setChangePassword(true)}>Change password</Button>}
          {changePassword && (
            <div className="w-full max-w-md py-2">
              <Suspense fallback={<p role="status">Loading password form…</p>}>
                <ChangePasswordForm remembered={remembered} />
              </Suspense>
            </div>
          )}
        </SettingsRow>
        {user?.auth_version === 2 && <PasskeySettings email={user.email} remembered={remembered} />}
        {user?.auth_version === 2 && (
          <SettingsRow title="Phone sign-in" about="Use this account in a phone browser or from your home screen.">
            {phone ? (
              <Suspense fallback={<p role="status">Opening phone sign-in…</p>}>
                <PhoneApproval key={user.id} id={user.id} email={user.email} remembered={remembered} close={() => setPhone(false)} />
              </Suspense>
            ) : <Button type="button" variant="secondary" onClick={() => setPhone(true)}>Sign in a phone</Button>}
          </SettingsRow>
        )}
        {window.isSecureContext && window.location.protocol === 'https:' && <InstallHelp />}
        <TerminalKeys />
      </SettingsGroup>

      {isTenantAdmin(user) && (
        <SettingsGroup title="Your organization">
          <SettingsLink to="/settings/credentials" title="Device credentials" about="Saved logins TOD uses to reach devices, and which devices use them" />
          <SettingsLink to="/settings/snmp-profiles" title="SNMP collection templates" about="The OIDs and MIBs TOD collects from a kind of SNMP device" />
          <SettingsLink to="/settings/api-keys" title="TOD API keys" about="Keys that let a program or script use TOD" />
        </SettingsGroup>
      )}

      {isSuperAdmin(user) && (
        <SettingsGroup title="This installation">
          <HttpsStatus />
          <SystemEmail />
          <SettingsRow title="WinBox sessions" about="Clear sessions that are stuck, and the limit on opening new ones">
            <Button variant="secondary" onClick={() => void clearSessions()}>Clear</Button>
          </SettingsRow>
        </SettingsGroup>
      )}

      <SettingsGroup title="Your data">
        <SettingsRow title="Download your data" about="Everything TOD holds about you, as a JSON file">
          <Button variant="secondary" onClick={() => void handleExportData()} disabled={isExporting}>{isExporting ? 'Downloading…' : 'Download'}</Button>
        </SettingsRow>
        <SettingsLink to="/privacy" title="Privacy" about="What TOD does with data, and your rights" />
        <SettingsRow title="Delete your account" about="Your account and personal data go for good">
          <Button variant="destructive" onClick={() => setShowDeleteDialog(true)}>Delete…</Button>
        </SettingsRow>
      </SettingsGroup>

      <p className="mt-8 text-sm text-text-muted">
        <Link to="/about" className="text-accent hover:underline">{APP_VERSION} · About &amp; licensing</Link>{' '}
        <a href="/api/docs" target="_blank" rel="noopener noreferrer" className="ml-4 text-accent hover:underline">API documentation</a>
      </p>

      <Dialog open={showDeleteDialog} onOpenChange={open => { if (!open && !isDeleting) closeDelete() }}>
        <DialogContent className="max-w-lg">
          <DialogHeader><DialogTitle>Delete your account?</DialogTitle></DialogHeader>
          <form className="space-y-5 text-sm" onSubmit={e => { e.preventDefault(); void handleDeleteAccount() }}>
            <DialogDescription>
              This can’t be undone. It removes your account, your TOD API keys and your encryption keys. Your entries in the audit log stay, without your name.
            </DialogDescription>
            {user?.auth_version === 2 && !remembered && (
              <div>
                <Label htmlFor="delete-secret-key">Secret Key from your Emergency Kit</Label>
                <Input id="delete-secret-key" className="mt-2" type="password" autoComplete="off" value={accountSecretKey} onChange={e => setAccountSecretKey(e.target.value)} />
              </div>
            )}
            <div>
              <Label htmlFor="delete-password">Current password</Label>
              <Input id="delete-password" className="mt-2" type="password" autoComplete="current-password" value={accountPassword} onChange={e => setAccountPassword(e.target.value)} />
            </div>
            <div>
              <Label htmlFor="delete-confirm">Type DELETE to confirm</Label>
              <Input id="delete-confirm" className="mt-2" autoComplete="off" value={deleteConfirmation} onChange={e => setDeleteConfirmation(e.target.value)} />
            </div>
            {deleteError && <p role="alert" className="text-error">{deleteError}</p>}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="secondary" disabled={isDeleting} onClick={closeDelete}>Cancel</Button>
              <Button type="submit" variant="destructive" disabled={deleteConfirmation !== 'DELETE' || !accountPassword || isDeleting}>
                {isDeleting ? 'Deleting…' : 'Delete my account'}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  )
}
