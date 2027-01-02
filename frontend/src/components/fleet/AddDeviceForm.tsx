import { NativeSelect } from '@/components/ui/native-select'
import { InterfacePicker, type Selection } from './InterfacePicker'
import { useEffect, useId, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, XCircle, List, Loader2, Plus } from 'lucide-react'
import {
  devicesApi,
  vpnApi,
  credentialProfilesApi,
  type CredentialProfileResponse,
  type DeviceResponse,
  type SubnetScanResponse,
} from '@/lib/api'
import { useAuth, canWrite, isSuperAdmin } from '@/lib/auth'
import { toast } from '@/components/ui/toast'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs'
import { VpnOnboardingWizard } from '@/components/vpn/VpnOnboardingWizard'
import { BulkAddForm } from '@/components/fleet/BulkAddForm'
import { SubnetScanForm } from '@/components/fleet/SubnetScanForm'
import { ScanResultsList } from '@/components/fleet/ScanResultsList'
import { IntegrationPreview } from '@/components/fleet/IntegrationPreview'
import { ProxmoxSetup } from '@/components/fleet/ProxmoxSetup'
import { SshKeySelect } from './SshKeySelect'
import { CredentialProfileForm } from '@/components/settings/CredentialProfileForm'
import {
  AddedDevices,
  VerifyConnectivityStep,
  type AddedDevice,
} from '@/components/setup/VerifyConnectivityStep'

type Adding = 'address' | 'controller' | 'network'

const CHOICES: { id: Adding; label: string; line: string }[] = [
  {
    id: 'address',
    label: 'A device by address',
    line: 'TOD connects to one RouterOS or SNMP device and starts polling it. Needs its IP address and a device credential.',
  },
  {
    id: 'controller',
    label: 'A controller',
    line: 'TOD reads the devices a UniFi or Proxmox VE controller manages. Needs a read-only API key or token from the controller.',
  },
  {
    id: 'network',
    label: 'A network to scan',
    line: 'TOD finds RouterOS devices only, by their API ports 8728 and 8729. Needs an address range of up to 4096 addresses and a RouterOS login.',
  },
]

interface Props {
  tenantId: string
  open: boolean
  onClose: () => void
  /** Open on this choice instead of the question. The question stays one step away. */
  start?: Adding
  /** Render in the page instead of in a dialog. */
  inline?: boolean
  /** Told about a single device once it is saved, in place of the result shown here. */
  onAdded?: (device: DeviceResponse, discovered?: number) => void
  /** Open on the result for a device saved earlier. */
  resumeDeviceId?: string
  doneLabel?: string
  cancelLabel?: string
}

type ConnectionStatus = 'idle' | 'success' | 'error'

export function AddDeviceForm(props: Props) {
  // Changing organization clears pending secrets and all profile selections.
  return <DeviceEntry key={props.tenantId} {...props} />
}

function DeviceEntry({
  tenantId,
  open,
  onClose,
  start,
  inline = false,
  onAdded,
  resumeDeviceId,
  doneLabel,
  cancelLabel = 'Cancel',
}: Props) {
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const ids = useId()

  // What is being added. Empty while the question is showing.
  const [adding, setAdding] = useState<Adding | null>(start ?? null)
  const [left, setLeft] = useState<Adding | null>(null)
  const [scan, setScan] = useState<SubnetScanResponse | null>(null)
  const chosen = useRef<HTMLDivElement>(null)
  const back = useRef<HTMLButtonElement>(null)
  const question = useRef<HTMLDivElement>(null)

  // What was saved, once something has been. Shown in place of the forms.
  const [result, setResult] = useState<
    { deviceId: string; discovered?: number } | { devices: AddedDevice[] } | null
  >(resumeDeviceId ? { deviceId: resumeDeviceId } : null)

  // Which device form is showing, and whether a credential is being created for it.
  const [tab, setTab] = useState('routeros')
  const [newCredential, setNewCredential] = useState(false)
  const [credentialClosed, setCredentialClosed] = useState(false)
  const credential = useRef<HTMLElement>(null)

  // The control that was pressed is gone after a choice is made or undone. Keep focus in view.
  useEffect(() => {
    if (adding && !chosen.current?.contains(document.activeElement)) back.current?.focus()
    if (!adding && left)
      question.current?.querySelector<HTMLElement>(`[data-choice="${left}"]`)?.focus()
  }, [adding, left])
  useEffect(() => {
    if (newCredential)
      credential.current?.querySelector<HTMLElement>('button, input')?.focus()
    else if (credentialClosed)
      chosen.current?.querySelector<HTMLElement>('[data-new-credential]')?.focus()
  }, [newCredential, credentialClosed])

  const unavailable = (id: Adding) =>
    id === 'controller'
      ? isSuperAdmin(user) ? null : 'Only a super admin can connect a controller.'
      : canWrite(user) ? null : 'Only an operator or an administrator can add devices.'

  // RouterOS state
  const [useProfile, setUseProfile] = useState(false)
  const [showBulk, setShowBulk] = useState(false)
  const [rosProfileId, setRosProfileId] = useState('')
  const [sshProfileId, setSshProfileId] = useState('')
  const certificateInput = useRef<HTMLInputElement>(null)
  const [form, setForm] = useState({
    hostname: '',
    ip_address: '',
    api_port: '8728',
    api_ssl_port: '8729',
    ssh_port: '22',
    tls_mode: 'auto',
    certificate: '',
    username: '',
    password: '',
  })
  const verifyFirst = form.tls_mode === 'verify_first'

  // SNMP state
  const [showSnmpBulk, setShowSnmpBulk] = useState(false)
  const [selection,setSelection]=useState<Selection|null>(null)
  const [snmpName, setSnmpName] = useState('')
  const [snmpIp, setSnmpIp] = useState('')
  const [snmpCredProfileId, setSnmpCredProfileId] = useState('')
  // Shared state
  const [error, setError] = useState<string | null>(null)
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>('idle')

  // Check if VPN is enabled for this tenant
  const { data: vpnConfig } = useQuery({
    queryKey: ['vpn-config', tenantId],
    queryFn: () => vpnApi.getConfig(tenantId),
    enabled: open && !!tenantId,
  })

  const vpnEnabled = vpnConfig?.is_enabled ?? false

  // RouterOS credential profiles
  const { data: rosProfiles } = useQuery({
    queryKey: ['credential-profiles', tenantId, 'routeros'],
    queryFn: () => credentialProfilesApi.list(tenantId, 'routeros'),
    enabled: open && !!tenantId,
  })

  // SNMP credential profiles (all SNMP types — v2c and v3)
  const { data: snmpCredProfiles } = useQuery({
    queryKey: ['credential-profiles', tenantId, 'snmp'],
    queryFn: () => credentialProfilesApi.list(tenantId),
    enabled: open && !!tenantId,
  })

  // RouterOS single-add mutation
  const rosMutation = useMutation({
    mutationFn: () => {
      return devicesApi.create(tenantId, {
        hostname: form.hostname.trim() || undefined,
        ip_address: form.ip_address,
        device_type: 'routeros',
        api_port: parseInt(form.api_port) || 8728,
        api_ssl_port: parseInt(form.api_ssl_port) || 8729,
        ssh_port: Number(form.ssh_port),
        tls_mode: form.tls_mode,
        ...(verifyFirst && {
          expected_certificate_sha256: form.certificate.trim().replaceAll(':', '').toLowerCase(),
        }),
        ...(useProfile
          ? { credential_profile_id: rosProfileId }
          : { username: form.username, password: form.password }),
        ...(sshProfileId && { ssh_credential_profile_id: sshProfileId }),
      })
    },
    onSuccess: (device) => {
      setConnectionStatus('success')
      void queryClient.invalidateQueries({ queryKey: ['credential-profiles', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['credential-assignments', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['devices', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['tenants'] })
      toast({ title: `Device "${device.hostname}" added successfully` })
      if (onAdded) onAdded(device)
      else setResult({ deviceId: device.id })
    },
    onError: (err: unknown) => {
      setConnectionStatus('error')
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      if (typeof detail === 'string') setError(detail)
      else if (verifyFirst && Array.isArray(detail))
        setError('Check the fingerprint and make sure the API and poller are up to date.')
      else setError('Connection failed. Check the IP address, port, and credentials.')
    },
  })

  const snmpMutation = useMutation({
    mutationFn: async () => {
      const selectedProfile = snmpCredProfileList.find((p) => p.id === snmpCredProfileId)
      if (!selectedProfile) throw new Error('Select a device credential')

      const snmpVersion = selectedProfile.credential_type === 'snmp_v3' ? 'v3' : 'v2c'

      const device = await devicesApi.create(tenantId, {
        hostname: snmpName.trim() || snmpIp.trim(),
        ip_address: snmpIp.trim(),
        device_type: 'snmp',
        snmp_version: snmpVersion,
        credential_profile_id: snmpCredProfileId,
        interface_selection:selection??undefined,
      })
      return device
    },
    onSuccess: (device) => {
      setConnectionStatus('success')
      void queryClient.invalidateQueries({ queryKey: ['credential-profiles', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['credential-assignments', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['devices', tenantId] })
      void queryClient.invalidateQueries({ queryKey: ['tenants'] })
      toast({ title: `Device "${device.hostname}" added. Polling will confirm availability.` })
      const discovered = selection ? Object.keys(selection).length : undefined
      if (onAdded) onAdded(device, discovered)
      else setResult({ deviceId: device.id, discovered })
    },
    onError: (err: unknown) => {
      setConnectionStatus('error')
      const detail =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ??
        'Could not add device. Check the IP address and device credential.'
      setError(detail)
    },
  })

  const handleClose = () => {
    setForm({
      hostname: '',
      ip_address: '',
      api_port: '8728',
      api_ssl_port: '8729',
      ssh_port: '22',
      tls_mode: 'auto',
      certificate: '',
      username: '',
      password: '',
    })
    setSelection(null)
    setSnmpName('')
    setSnmpIp('')
    setSnmpCredProfileId('')
    setRosProfileId('')
    setSshProfileId('')
    setUseProfile(false)
    setShowBulk(false)
    setShowSnmpBulk(false)
    setError(null)
    setConnectionStatus('idle')
    setAdding(start ?? null)
    setLeft(null)
    setTab('routeros')
    setNewCredential(false)
    setCredentialClosed(false)
    setResult(null)
    setScan(null)
    onClose()
  }

  const handleVpnSuccess = () => {
    void queryClient.invalidateQueries({ queryKey: ['devices', tenantId] })
    void queryClient.invalidateQueries({ queryKey: ['vpn-peers', tenantId] })
    handleClose()
  }

  const handleRosSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (rosMutation.isPending) return
    if (!form.ip_address.trim()) {
      setError('IP address is required')
      return
    }
    if (useProfile && !rosProfileId) {
      setError('Select a device credential')
      return
    }
    if (!useProfile && (!form.username.trim() || !form.password.trim())) {
      setError('Username and password are required')
      return
    }
    if (verifyFirst && !/^(?:[a-f\d]{64}|(?:[a-f\d]{2}:){31}[a-f\d]{2})$/i.test(form.certificate.trim())) {
      setError('Enter 64 hexadecimal digits, with or without colons between pairs.')
      certificateInput.current?.focus()
      return
    }
    setError(null)
    setConnectionStatus('idle')
    rosMutation.mutate()
  }

  const handleSnmpSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!snmpIp.trim()) {
      setError('IP address is required')
      return
    }
    if (!snmpCredProfileId) {
      setError('Select a device credential')
      return
    }
    setError(null)
    setConnectionStatus('idle')
    snmpMutation.mutate()
  }

  const updateRos =
    (field: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
      const value = e.target.value
      const reset = field === 'ip_address' || field === 'api_ssl_port' || field === 'tls_mode'
      setForm((f) => ({ ...f, ...(reset && { certificate: '' }), [field]: value }))
      if (error) setError(null)
      setConnectionStatus('idle')
    }

  const statusBanner = (
    <>
      {connectionStatus === 'success' && (
        <div className="flex items-center gap-2 rounded-md bg-success/10 border border-success/50 px-3 py-2">
          <CheckCircle2 className="h-4 w-4 text-success flex-shrink-0" />
          <p className="text-xs text-success">Device added successfully</p>
        </div>
      )}
      {error && (
        <div role="alert" className="flex items-center gap-2 rounded-md bg-error/10 border border-error/50 px-3 py-2">
          <XCircle className="h-4 w-4 text-error flex-shrink-0" />
          <p className="text-xs text-error">{error}</p>
        </div>
      )}
    </>
  )

  // Helper to get profile list as array (list() already unwraps the wrapper)
  const rosProfileList = (rosProfiles ?? []).filter((p) => p.credential_type === 'routeros')
  const snmpCredProfileList: CredentialProfileResponse[] = (snmpCredProfiles ?? []).filter(
    (p) => p.credential_type === 'snmp_v2c' || p.credential_type === 'snmp_v3',
  )

  const closeCredential = () => {
    setNewCredential(false)
    setCredentialClosed(true)
  }
  const chooseNewCredential = (profile: CredentialProfileResponse) => {
    // Show it as chosen at once. The list is read again from the server behind this.
    for (const kind of ['routeros', 'snmp'])
      queryClient.setQueryData<CredentialProfileResponse[]>(
        ['credential-profiles', tenantId, kind],
        (old) => [...(old ?? []).filter((p) => p.id !== profile.id), profile],
      )
    if (profile.credential_type === 'routeros') setRosProfileId(profile.id)
    else {
      setSnmpCredProfileId(profile.id)
      setSelection(null)
    }
    closeCredential()
  }
  const newCredentialButton = (
    <button
      type="button"
      data-new-credential
      onClick={() => {
        setError(null)
        setNewCredential(true)
      }}
      className="rounded-sm text-xs text-accent underline hover:text-accent-hover focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      New device credential
    </button>
  )

  // ─── RouterOS Tab ───────────────────────────────────────────────────────────

  const routerosTab = showBulk ? (
    <BulkAddForm key={tenantId}
      tenantId={tenantId}
      deviceType="routeros"
      onClose={handleClose}
      onSuccess={(answer) =>
        setResult({
          devices: answer.results.map((r) => ({
            id: r.success ? r.device_id : null,
            hostname: r.hostname,
            ip_address: r.ip_address,
            routeros: true,
            error: r.error,
          })),
        })
      }
      onBack={() => setShowBulk(false)}
    />
  ) : (
    <form onSubmit={handleRosSubmit} className="space-y-4">
      <div className="flex justify-end">
        <button
          type="button"
          onClick={() => setUseProfile(!useProfile)}
          disabled={rosMutation.isPending}
          className="text-xs text-accent hover:text-accent-hover transition-colors"
        >
          {useProfile ? 'Enter credentials manually' : 'Use a device credential'}
        </button>
      </div>

      <fieldset disabled={rosMutation.isPending} className="grid min-w-0 grid-cols-2 gap-3">
        {useProfile && (
          <div className="col-span-2 space-y-1.5">
            <Label htmlFor="ros-credential">Device credential *</Label>
            <Select value={rosProfileId} onValueChange={setRosProfileId}>
              <SelectTrigger id="ros-credential">
                <SelectValue placeholder="Select device credential..." />
              </SelectTrigger>
              <SelectContent>
                {rosProfileList.map((p) => (
                  <SelectItem key={p.id} value={p.id}>
                    {p.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {newCredentialButton}
          </div>
        )}

        <div className="col-span-2 space-y-1.5">
          <Label htmlFor="ros-ip">IP Address *</Label>
          <Input
            id="ros-ip"
            value={form.ip_address}
            onChange={updateRos('ip_address')}
            placeholder="192.168.1.1"
            autoFocus
          />
        </div>

        <div className="col-span-2 space-y-1.5">
          <Label htmlFor="ros-hostname">Display Name</Label>
          <Input
            id="ros-hostname"
            value={form.hostname}
            onChange={updateRos('hostname')}
            placeholder="Uses router identity when blank"
          />
        </div>

        <details className="col-span-2">
          <summary className="cursor-pointer text-sm">Advanced ports</summary>
          <div className="grid gap-3 sm:grid-cols-3 mt-2">
        <div className="space-y-1.5">
          <Label htmlFor="ros-api-port">API Port</Label>
          <Input
            id="ros-api-port"
            value={form.api_port}
            onChange={updateRos('api_port')}
            placeholder="8728"
            type="number"
          />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="ros-ssl-port">TLS API Port</Label>
          <Input
            id="ros-ssl-port"
            value={form.api_ssl_port}
            onChange={updateRos('api_ssl_port')}
            placeholder="8729"
            type="number"
          />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="ros-ssh-port">SSH Port</Label>
          <Input id="ros-ssh-port" value={form.ssh_port} onChange={updateRos('ssh_port')}
            type="number" min={1} max={65535} required />
        </div>
          </div>
        </details>
        <div className="col-span-2 min-w-0 space-y-1.5">
          <Label htmlFor="ros-tls-mode">API Connection</Label>
          <NativeSelect id="ros-tls-mode" value={form.tls_mode}
            onChange={updateRos('tls_mode')}
            className="w-full rounded-md border border-border bg-panel px-3 py-2 text-sm">
            <option value="auto">TLS (automatic)</option>
            <option value="verify_first">Verify fingerprint before login</option>
            <option value="insecure">TLS (skip certificate verification)</option>
            <option value="plain">Plain API (unencrypted)</option>
          </NativeSelect>
          {verifyFirst ? (
            <div className="space-y-1.5 pt-2">
              <Label htmlFor="ros-cert">SHA-256 certificate fingerprint *</Label>
              <Input id="ros-cert" ref={certificateInput} required maxLength={128}
                aria-describedby="ros-cert-help" autoComplete="off" spellCheck={false}
                className="font-mono" value={form.certificate} onChange={updateRos('certificate')} />
              <p id="ros-cert-help" className="text-xs text-text-muted">
                In a trusted WinBox session, check which certificate IP → Services → api-ssl uses.
                Copy its fingerprint from System → Certificates. TOD checks it before login,
                then remembers the public key.
              </p>
            </div>
          ) : (
            <p className="text-xs text-text-muted">
              {form.tls_mode === 'auto' && 'TOD checks the configured certificate authority or remembers the router’s key on first contact. A changed key stops polling.'}
              {form.tls_mode === 'insecure' && 'TLS encrypts the connection but skips certificate and public key checks.'}
              {form.tls_mode === 'plain' && 'Plain API uses the API port and sends credentials without encryption.'}
            </p>
          )}
        </div>

        {!useProfile && (
          <>
            <div className="col-span-2 space-y-1.5">
              <Label htmlFor="ros-username">Username *</Label>
              <Input
                id="ros-username"
                value={form.username}
                onChange={updateRos('username')}
                placeholder="admin"
                autoComplete="off"
              />
            </div>

            <div className="col-span-2 space-y-1.5">
              <Label htmlFor="ros-password">Password *</Label>
              <Input
                id="ros-password"
                type="password"
                value={form.password}
                onChange={updateRos('password')}
                placeholder="••••••••"
                autoComplete="new-password"
              />
            </div>
          </>
        )}
        <div className="col-span-2 min-w-0">
          <SshKeySelect tenantId={tenantId} value={sshProfileId} onChange={setSshProfileId} />
        </div>
      </fieldset>

      {statusBanner}

      <DialogFooter className="flex items-center justify-between">
        <button
          type="button"
          onClick={() => setShowBulk(true)}
          disabled={rosMutation.isPending}
          className="flex items-center gap-1.5 text-xs text-text-secondary hover:text-text-primary transition-colors"
        >
          <List className="h-3.5 w-3.5" />
          Add Multiple
        </button>
        <div className="flex gap-2">
          <Button type="button" variant="ghost" onClick={handleClose} size="sm">
            {cancelLabel}
          </Button>
          <Button type="submit" size="sm" disabled={rosMutation.isPending}>
            {rosMutation.isPending ? 'Connecting...' : 'Add Device'}
          </Button>
        </div>
      </DialogFooter>
    </form>
  )

  // ─── SNMP Tab ─────────────────────────────────────────────────────────────

  const snmpTab = showSnmpBulk ? (
    <BulkAddForm key={tenantId}
      tenantId={tenantId}
      deviceType="snmp"
      onClose={handleClose}
      onSuccess={(answer) =>
        setResult({
          devices: answer.results.map((r) => ({
            id: r.success ? r.device_id : null,
            hostname: r.hostname,
            ip_address: r.ip_address,
            routeros: false,
            error: r.error,
          })),
        })
      }
      onBack={() => setShowSnmpBulk(false)}
    />
  ) : (
    <form onSubmit={handleSnmpSubmit} className="space-y-4">
      <div className="space-y-3">
        <div className="space-y-1.5">
          <Label htmlFor="snmp-ip">IP Address *</Label>
          <Input
            id="snmp-ip"
            value={snmpIp}
            onChange={(e) => {
              setSnmpIp(e.target.value);setSelection(null)
              if (error) setError(null)
              setConnectionStatus('idle')
            }}
            placeholder="192.168.1.1"
            autoFocus
          />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="snmp-name">Display Name</Label>
          <Input id="snmp-name" value={snmpName} onChange={(e) => setSnmpName(e.target.value)} placeholder="Defaults to IP address" />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="snmp-credential">Device credential *</Label>
          {snmpCredProfileList.length === 0 ? (
            <p className="text-sm text-text-secondary">
              No SNMP device credential is saved yet.
            </p>
          ) : (
            <Select
              value={snmpCredProfileId}
              onValueChange={(v) => {
                setSnmpCredProfileId(v);setSelection(null)
                if (error) setError(null)
                setConnectionStatus('idle')
              }}
            >
              <SelectTrigger id="snmp-credential">
                <SelectValue placeholder="Select SNMP device credential..." />
              </SelectTrigger>
              <SelectContent>
                {snmpCredProfileList.map((p) => (
                  <SelectItem key={p.id} value={p.id}>
                    {p.name}{' '}
                    <span className="text-text-muted">
                      ({p.credential_type === 'snmp_v3' ? 'v3' : 'v2c'})
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          {newCredentialButton}
        </div>
      </div>

      {snmpIp.trim()&&snmpCredProfileId&&<>
      <InterfacePicker key={snmpIp+snmpCredProfileId} url={'/api/tenants/'+tenantId+'/snmp-profiles/discover-interfaces'} body={{address:snmpIp.trim(),credential_profile_id:snmpCredProfileId}} onChange={setSelection} disabled={snmpMutation.isPending}/>
      <p className="text-xs text-text-secondary">Skip discovery to use the default SNMP collection template.</p>
      </>}
      {statusBanner}

      <DialogFooter className="flex items-center justify-between">
        <button
          type="button"
          onClick={() => setShowSnmpBulk(true)}
          className="flex items-center gap-1.5 text-xs text-text-secondary hover:text-text-primary transition-colors"
        >
          <List className="h-3.5 w-3.5" />
          Add Multiple
        </button>
        <div className="flex gap-2">
          <Button type="button" variant="ghost" onClick={handleClose} size="sm">
            {cancelLabel}
          </Button>
          <Button type="submit" size="sm" disabled={snmpMutation.isPending || (selection!==null&&!Object.keys(selection).length) || !snmpIp.trim() || !snmpCredProfileId}>
            {snmpMutation.isPending ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Adding...
              </>
            ) : (
              <>
                <Plus className="h-3.5 w-3.5" />
                Add Device
              </>
            )}
          </Button>
        </div>
      </DialogFooter>
    </form>
  )

  const byAddress = newCredential ? (
    <section ref={credential} aria-labelledby={ids + 'credential'} className="space-y-3">
      <h3 id={ids + 'credential'} className="text-sm font-medium">
        New device credential
      </h3>
      <CredentialProfileForm
        tenantId={tenantId}
        types={tab === 'snmp' ? ['snmp_v2c', 'snmp_v3'] : ['routeros']}
        onSaved={chooseNewCredential}
        onCancel={closeCredential}
      />
    </section>
  ) : (
    <Tabs value={tab} onValueChange={setTab}>
      <TabsList className="w-full">
        <TabsTrigger value="routeros" className="flex-1">
          RouterOS
        </TabsTrigger>
        <TabsTrigger value="snmp" className="flex-1">
          SNMP
        </TabsTrigger>
        {vpnEnabled && (
          <TabsTrigger value="vpn" className="flex-1">
            VPN
          </TabsTrigger>
        )}
      </TabsList>
      <TabsContent value="routeros" className="mt-4">
        {routerosTab}
      </TabsContent>
      <TabsContent value="snmp" className="mt-4">
        {snmpTab}
      </TabsContent>
      {vpnEnabled && (
        <TabsContent value="vpn" className="mt-4">
          <VpnOnboardingWizard
            tenantId={tenantId}
            onSuccess={handleVpnSuccess}
            onCancel={handleClose}
          />
        </TabsContent>
      )}
    </Tabs>
  )

  const controller = (
    <div className="space-y-3">
      <p className="text-sm text-text-secondary">
        Connect the controller, then choose which of its devices to monitor.
      </p>
      <div className="flex flex-wrap gap-2">
        <IntegrationPreview tenantId={tenantId} label="Connect UniFi" mode="connect" />
        <ProxmoxSetup base={'/api/tenants/' + tenantId} />
      </div>
    </div>
  )

  const network = (
    <div className="space-y-4">
      <SubnetScanForm tenantId={tenantId} onResults={setScan} />
      {scan && (
        <div
          role="region"
          aria-label="Scan results, scrolls sideways"
          tabIndex={0}
          className="overflow-x-auto rounded-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <ScanResultsList
            tenantId={tenantId}
            results={scan}
            onDone={(answer) =>
              setResult({
                devices: [
                  ...answer.added.map((d) => ({
                    id: d.id,
                    hostname: d.hostname,
                    ip_address: d.ip_address,
                    routeros: true,
                    error: null,
                  })),
                  ...answer.failed.map((d) => ({
                    id: null,
                    hostname: null,
                    ip_address: d.ip_address,
                    routeros: true,
                    error: d.error,
                  })),
                ],
              })
            }
          />
        </div>
      )}
    </div>
  )

  const body = result ? (
    <div className="mt-2">
      {'devices' in result ? (
        <AddedDevices
          tenantId={tenantId}
          devices={result.devices}
          onComplete={handleClose}
          doneLabel={doneLabel}
        />
      ) : (
        <VerifyConnectivityStep
          tenantId={tenantId}
          deviceId={result.deviceId}
          discovered={result.discovered}
          onComplete={handleClose}
          doneLabel={doneLabel}
        />
      )}
    </div>
  ) : adding ? (
    <div ref={chosen} className="mt-2 space-y-3">
      {!newCredential && <button
        ref={back}
        type="button"
        onClick={() => {
          setLeft(adding)
          setAdding(null)
          setScan(null)
          setError(null)
          setConnectionStatus('idle')
        }}
        className="rounded-sm text-xs text-accent underline hover:text-accent-hover focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        Change what you are adding
      </button>}
      {adding === 'address' ? byAddress : adding === 'controller' ? controller : network}
      {adding !== 'address' && (
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={handleClose} size="sm">
            {cancelLabel}
          </Button>
        </DialogFooter>
      )}
    </div>
  ) : (
    <div className="mt-2">
      <div ref={question} role="group" aria-labelledby={ids + 'question'} className="space-y-2">
        <h3 id={ids + 'question'} className="text-sm font-medium">
          What are you adding?
        </h3>
        {CHOICES.map(({ id, label, line }) => {
          const reason = unavailable(id)
          return (
            <button
              key={id}
              type="button"
              data-choice={id}
              aria-labelledby={ids + id}
              aria-describedby={ids + id + 'line'}
              aria-disabled={reason ? true : undefined}
              onClick={() => {
                if (!reason) setAdding(id)
              }}
              className={
                'block w-full rounded-md border border-border px-3 py-2 text-left focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring ' +
                (reason ? 'cursor-not-allowed' : 'hover:border-accent')
              }
            >
              <span
                id={ids + id}
                className={'block text-sm font-medium ' + (reason ? 'text-text-muted' : '')}
              >
                {label}
              </span>
              <span id={ids + id + 'line'} className="block text-xs text-text-secondary">
                {line}
                {reason && <span className="block text-text-primary">Not available to you. {reason}</span>}
              </span>
            </button>
          )
        })}
      </div>
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={handleClose} size="sm">
          {cancelLabel}
        </Button>
      </DialogFooter>
    </div>
  )

  if (inline) return body

  return (
    <Dialog open={open} onOpenChange={(o) => !o && handleClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Add Device</DialogTitle>
        </DialogHeader>
        {body}
      </DialogContent>
    </Dialog>
  )
}
