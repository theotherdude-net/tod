import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import {
  snmpProfilesApi,
  type ProfileTestRequest,
  type ProfileTestResponse,
} from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { getErrorMessage } from '@/lib/errors'

// ─── Types ──────────────────────────────────────────────────────────────────

interface ProfileTestPanelProps {
  tenantId: string
  profileId: string | null
}

type SNMPVersion = 'v1' | 'v2c' | 'v3'
type SecurityLevel = 'no_auth_no_priv' | 'auth_no_priv' | 'auth_priv'

const SECURITY_LEVELS: { value: SecurityLevel; label: string }[] = [
  { value: 'no_auth_no_priv', label: 'No authentication' },
  { value: 'auth_no_priv', label: 'Authentication' },
  { value: 'auth_priv', label: 'Authentication and privacy' },
]

const AUTH_PROTOCOLS = ['SHA256', 'SHA384', 'SHA512'] as const
const PRIV_PROTOCOLS = ['AES128', 'AES256'] as const

// ─── Component ──────────────────────────────────────────────────────────────

export function ProfileTestPanel({ tenantId, profileId }: ProfileTestPanelProps) {
  // ─── Form state ──────────────────────────────────────────────────────

  const [ipAddress, setIpAddress] = useState('')
  const [snmpPort, setSnmpPort] = useState('161')
  const [snmpVersion, setSnmpVersion] = useState<SNMPVersion>('v2c')
  const [community, setCommunity] = useState('')
  const [securityLevel, setSecurityLevel] = useState<SecurityLevel>('auth_no_priv')
  const [username, setUsername] = useState('')
  const [authProtocol, setAuthProtocol] = useState('SHA256')
  const [authPassphrase, setAuthPassphrase] = useState('')
  const [privProtocol, setPrivProtocol] = useState('AES128')
  const [privPassphrase, setPrivPassphrase] = useState('')

  // ─── Test mutation ───────────────────────────────────────────────────

  const testMutation = useMutation({
    mutationFn: (data: ProfileTestRequest) =>
      snmpProfilesApi.testProfile(tenantId, profileId!, data),
  })

  function handleTest() {
    if (!profileId || !ipAddress.trim()) return

    const request: ProfileTestRequest = {
      ip_address: ipAddress.trim(),
      snmp_version: snmpVersion,
    }

    const port = parseInt(snmpPort, 10)
    if (!isNaN(port) && port !== 161) request.snmp_port = port

    if (snmpVersion === 'v1' || snmpVersion === 'v2c') {
      if (community.trim()) request.community = community.trim()
    } else {
      request.security_level = securityLevel
      if (username.trim()) request.username = username.trim()
      if (securityLevel === 'auth_no_priv' || securityLevel === 'auth_priv') {
        request.auth_protocol = authProtocol
        if (authPassphrase) request.auth_passphrase = authPassphrase
      }
      if (securityLevel === 'auth_priv') {
        request.priv_protocol = privProtocol
        if (privPassphrase) request.priv_passphrase = privPassphrase
      }
    }

    testMutation.mutate(request)
  }

  const result = testMutation.data as ProfileTestResponse | undefined

  const field = (id: string, label: string, input: React.ReactNode) => (
    <div><Label htmlFor={'test-' + id}>{label}</Label>{input}</div>
  )
  const choice = (id: string, value: string, change: (value: string) => void, options: [string, string][]) => (
    <NativeSelect id={'test-' + id} className="mt-2 w-full" value={value} onChange={(e) => change(e.target.value)}>
      {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
    </NativeSelect>
  )
  const same = (values: readonly string[]) => values.map((v): [string, string] => [v, v])
  const secured = snmpVersion === 'v3' && securityLevel !== 'no_auth_no_priv'
  return (
    <section aria-labelledby="try" className="rounded-lg border border-border bg-panel px-6 py-5">
      <h2 id="try" className="text-base font-semibold">Test against a device</h2>
      <p className="mt-1 text-text-secondary">Uses the saved SNMP collection template, not changes you have yet to save. What you enter here is not kept.</p>
      <form className="mt-4 space-y-5" onSubmit={(e) => { e.preventDefault(); handleTest() }}>
        <div className="grid gap-5 sm:grid-cols-[minmax(0,1fr)_7rem_7rem]">
          {field('ip', 'Address', <Input id="test-ip" className="mt-2" autoComplete="off" value={ipAddress} onChange={(e) => setIpAddress(e.target.value)} />)}
          {field('port', 'Port', <Input id="test-port" className="mt-2" type="number" min={1} max={65535} value={snmpPort} onChange={(e) => setSnmpPort(e.target.value)} />)}
          {field('version', 'SNMP', choice('version', snmpVersion, (v) => setSnmpVersion(v as SNMPVersion), same(['v1', 'v2c', 'v3'])))}
        </div>
        {snmpVersion !== 'v3' ? (
          <div className="max-w-sm">
            {field('community', 'Community', <Input id="test-community" className="mt-2" type="password" autoComplete="new-password" value={community} onChange={(e) => setCommunity(e.target.value)} />)}
          </div>
        ) : (
          <div className="grid gap-5 sm:grid-cols-2">
            {field('level', 'Security', choice('level', securityLevel, (v) => setSecurityLevel(v as SecurityLevel), SECURITY_LEVELS.map((l) => [l.value, l.label])))}
            {field('user', 'Username', <Input id="test-user" className="mt-2" autoComplete="off" value={username} onChange={(e) => setUsername(e.target.value)} />)}
            {secured && field('auth', 'Authentication', choice('auth', authProtocol, setAuthProtocol, same(AUTH_PROTOCOLS)))}
            {secured && field('auth-pass', 'Authentication passphrase', <Input id="test-auth-pass" className="mt-2" type="password" autoComplete="new-password" value={authPassphrase} onChange={(e) => setAuthPassphrase(e.target.value)} />)}
            {securityLevel === 'auth_priv' && field('priv', 'Privacy', choice('priv', privProtocol, setPrivProtocol, same(PRIV_PROTOCOLS)))}
            {securityLevel === 'auth_priv' && field('priv-pass', 'Privacy passphrase', <Input id="test-priv-pass" className="mt-2" type="password" autoComplete="new-password" value={privPassphrase} onChange={(e) => setPrivPassphrase(e.target.value)} />)}
          </div>
        )}
        <Button type="submit" variant="secondary" disabled={!profileId || !ipAddress.trim() || testMutation.isPending}>
          {testMutation.isPending ? 'Testing…' : 'Test'}
        </Button>
        {testMutation.isError && <p role="alert" className="text-error">{getErrorMessage(testMutation.error, 'The test did not run.')}</p>}
        {result && (result.success ? (
          <div role="status">
            <p className="text-success">The device answered.</p>
            <dl className="mt-1 text-text-secondary [overflow-wrap:anywhere]">
              {([['Name', result.device_info?.sys_name], ['Description', result.device_info?.sys_descr], ['sysObjectID', result.device_info?.sys_object_id]] as const)
                .map(([label, value]) => value && <div key={label} className="flex gap-3"><dt className="w-28 shrink-0">{label}</dt><dd>{value}</dd></div>)}
            </dl>
          </div>
        ) : <p role="alert" className="text-error">The device did not answer.{result.error && ' ' + result.error}</p>)}
      </form>
    </section>
  )
}
