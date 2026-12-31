import { useState, useEffect } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Commands } from './Commands'
import { Targets } from './Downstream'
import { vpnApi } from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useAuth, isTenantAdmin } from '@/lib/auth'
import { toast } from '@/components/ui/toast'
import { getErrorMessage } from '@/lib/errors'

interface Props {
  tenantId: string
  onSuccess: () => void
  onCancel: () => void
}

type Step = 'details' | 'commands' | 'waiting' | 'downstream'

interface OnboardResult {
  device_id: string
  peer_id: string
  hostname: string
  assigned_ip: string
  routeros_commands: string[]
}

export function VpnOnboardingWizard({ tenantId, onSuccess, onCancel }: Props) {
  const { user } = useAuth()
  const [step, setStep] = useState<Step>('details')
  const [form, setForm] = useState({ hostname: '', username: 'admin', password: '' })
  const [error, setError] = useState<string | null>(null)
  const [onboardResult, setOnboardResult] = useState<OnboardResult | null>(null)
  const [elapsed, setElapsed] = useState(0)

  const onboardMutation = useMutation({
    mutationFn: () => vpnApi.onboard(tenantId, form),
    onSuccess: (result) => {
      if (!result.routeros_commands.length) {
        toast({ title: 'Peer created. Ask a tenant administrator for its setup commands.' })
        onSuccess()
        return
      }
      setOnboardResult(result)
      setStep('commands')
    },
    onError: (err: unknown) => {
      setError(getErrorMessage(err, 'The router was not created. Try again.'))
    },
  })

  // Poll for tunnel handshake in waiting step
  const { data: peers } = useQuery({
    queryKey: ['vpn-peers', tenantId],
    queryFn: () => vpnApi.listPeers(tenantId),
    refetchInterval: step === 'waiting' ? 3000 : false,
    enabled: step === 'waiting',
  })

  // Check if our peer has a handshake
  const peerConnected = peers?.find(
    (p) => p.id === onboardResult?.peer_id && p.last_handshake
  )

  // Timer for waiting step
  useEffect(() => {
    if (step !== 'waiting') return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setElapsed(0)
    const interval = setInterval(() => setElapsed((e) => e + 1), 1000)
    return () => clearInterval(interval)
  }, [step])

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.hostname.trim() || !form.username.trim() || !form.password.trim()) {
      setError('All fields are required')
      return
    }
    setError(null)
    onboardMutation.mutate()
  }

  const update = (field: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => {
    setForm((f) => ({ ...f, [field]: e.target.value }))
    if (error) setError(null)
  }

  if (step === 'downstream' && onboardResult && isTenantAdmin(user)) {
    return (
      <div className="space-y-4">
        <h3 className="font-semibold">Devices behind {onboardResult.hostname}</h3>
        <p className="text-sm text-text-secondary">
          Reserve a private address and choose services. For automatic rules, verify the
          gateway SSH identity first. You can also return to VPN → Downstream monitoring.
        </p>
        <Targets tenant={tenantId} peer={onboardResult.peer_id} />
        <Button type="button" onClick={onSuccess}>Finish</Button>
      </div>
    )
  }

  // Step 1: Device Details
  if (step === 'details') {
    return (
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label htmlFor="vpn-hostname">Device Hostname *</Label>
            <Input
              id="vpn-hostname"
              value={form.hostname}
              onChange={update('hostname')}
              placeholder="router-branch-01"
              autoFocus
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="vpn-username">RouterOS Username *</Label>
            <Input
              id="vpn-username"
              value={form.username}
              onChange={update('username')}
              placeholder="admin"
              autoComplete="off"
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="vpn-password">RouterOS Password *</Label>
            <Input
              id="vpn-password"
              type="password"
              value={form.password}
              onChange={update('password')}
              placeholder="••••••••"
              autoComplete="new-password"
            />
          </div>
        </div>

        {error && <p role="alert" className="text-sm text-error">{error}</p>}

        <p className="text-sm text-text-secondary">
          {isTenantAdmin(user)
            ? "Next you get the commands to run in the router’s terminal."
            : 'A tenant administrator can retrieve the setup commands after you create the peer.'}
        </p>

        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
          <Button type="submit" disabled={onboardMutation.isPending}>
            {onboardMutation.isPending ? 'Creating…' : 'Next'}
          </Button>
        </div>
      </form>
    )
  }

  // Step 2: RouterOS Commands
  if (step === 'commands' && onboardResult) {
    return (
      <div className="space-y-4">
        <p className="text-sm">Run these once in the terminal of {onboardResult.hostname}. They make the tunnel and give the router the address {onboardResult.assigned_ip}.</p>
        <Commands lines={onboardResult.routeros_commands} />

        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onCancel}>
            Close
          </Button>
          <Button onClick={() => setStep('waiting')}>
            I've pasted the commands
          </Button>
        </div>
      </div>
    )
  }

  // Step 3: Waiting for Connection
  return (
    <div className="space-y-4 py-2">
      <div role="status" className="text-sm">
        <p className={peerConnected ? 'font-medium text-success' : 'font-medium'}>
          {peerConnected ? onboardResult?.hostname + ' is connected' : 'Waiting for ' + onboardResult?.hostname}
        </p>
        <p className="mt-1 text-text-secondary">
          {peerConnected ? 'TOD will start polling it shortly.' : 'TOD notices the tunnel by itself once the commands have run.'}
        </p>
      </div>

      {elapsed >= 120 && !peerConnected && (
        <div className="text-sm text-text-secondary">
          <p className="text-warning">Two minutes without a tunnel. Check that:</p>
          <ul className="mt-1 list-inside list-disc">
            <li>the commands ran without an error in the terminal</li>
            <li>the router can reach the VPN’s server address over UDP</li>
            <li>no firewall on the way stops WireGuard</li>
          </ul>
        </div>
      )}

      <div className="flex justify-end gap-2">
        {peerConnected && isTenantAdmin(user) && (
          <Button type="button" variant="secondary" onClick={() => setStep('downstream')}>
            Add downstream devices
          </Button>
        )}
        {peerConnected ? (
          <Button type="button" onClick={onSuccess}>Finish</Button>
        ) : (
          <Button type="button" variant="ghost" onClick={onCancel}>
            Close (device saved, connect later)
          </Button>
        )}
      </div>
    </div>
  )
}
