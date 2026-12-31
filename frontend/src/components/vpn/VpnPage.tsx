import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { DeviceLink } from '@/components/ui/device-link'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { metricsApi, vpnApi, type VpnConfigResponse, type VpnPeerResponse } from '@/lib/api'
import { canWrite, isSuperAdmin, isTenantAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { useUIStore } from '@/lib/store'
import { counted, formatDateTime } from '@/lib/utils'
import { Commands } from './Commands'
import { Downstream } from './Downstream'

const SHOWN = 50
const list = 'divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel'

export function VpnPage() {
  const { user } = useAuth()
  const selected = useUIStore(s => s.selectedTenantId)
  const tenantId = isSuperAdmin(user) ? selected : user?.tenant_id
  return (
    <>
      <PageHeader>VPN</PageHeader>
      <p className="mt-2 text-text-secondary">
        {tenantId ? 'WireGuard tunnels that bring routers to TOD from anywhere, with no port forwarding on their side.'
          : 'Select an organization in the header to manage its VPN.'}
      </p>
      {tenantId && <Tunnels key={tenantId} tenantId={tenantId} />}
    </>
  )
}

interface Reading { isError: boolean; error: unknown; refetch: () => unknown }

function NotRead({ query, what }: { query: Reading; what: string }) {
  return (
    <p role="alert" className="mb-3">
      {getErrorMessage(query.error, `The ${what} did not load.`)}{' '}
      <Button size="sm" variant="secondary" onClick={() => void query.refetch()}>Try again</Button>
    </p>
  )
}

function Tunnels({ tenantId }: { tenantId: string }) {
  const { user } = useAuth()
  const client = useQueryClient()
  const writable = canWrite(user)
  const [adding, setAdding] = useState(false)
  const [addressing, setAddressing] = useState(false)
  const [commandsFor, setCommandsFor] = useState<VpnPeerResponse>()
  const config = useQuery({ queryKey: ['vpn-config', tenantId], queryFn: () => vpnApi.getConfig(tenantId), retry: false })
  const peers = useQuery({
    queryKey: ['vpn-peers', tenantId],
    queryFn: () => vpnApi.listPeers(tenantId),
    enabled: !!config.data,
    refetchInterval: 15000,
    retry: false,
  })
  const change = useMutation({
    mutationFn: async ({ run }: { run: () => Promise<unknown>; done: string }) => { await run() },
    onSuccess: (_, { done }) => {
      toast({ title: done })
      for (const key of ['vpn-config', 'vpn-peers']) void client.invalidateQueries({ queryKey: [key, tenantId] })
    },
    onError: err => toast({ title: 'That did not go through', description: getErrorMessage(err), variant: 'destructive' }),
  })

  if (config.isPending) return <p role="status" className="mt-6 text-sm text-text-secondary">Loading VPN…</p>
  if (config.data === undefined) return <div className="mt-6 text-sm"><NotRead query={config} what="VPN settings" /></div>
  const vpn = config.data
  if (!vpn)
    return writable ? (
      <Button className="mt-5" disabled={change.isPending} onClick={() => change.mutate({ run: () => vpnApi.setup(tenantId), done: 'VPN enabled' })}>
        {change.isPending ? 'Setting up…' : 'Enable VPN'}
      </Button>
    ) : <p className="mt-6 text-sm text-text-secondary">Not set up yet. An operator can enable it.</p>

  const now = peers.dataUpdatedAt
  const connected = (p: VpnPeerResponse) => !!p.last_handshake && now - Date.parse(p.last_handshake) < 180000
  const routers = peers.data ?? []
  return (
    <>
      {config.isError && <div className="mt-6 text-sm"><NotRead query={config} what="VPN settings" /></div>}
      <div className={'mt-6 text-sm ' + list}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3.5">
          <div className="min-w-0 flex-1 basis-56">
            <p className={vpn.is_enabled ? 'font-medium' : 'font-medium text-warning'}>{vpn.is_enabled ? 'On' : 'Off'}</p>
            <p className="mt-0.5 text-text-secondary">
              {!vpn.is_enabled ? 'No tunnel is accepted until it is turned on.'
                : !peers.data ? 'Subnet ' + vpn.subnet
                  : `${routers.filter(connected).length} of ${counted(routers.length, 'router', 'routers')} connected. Subnet ${vpn.subnet}`}
            </p>
          </div>
          {writable && (
            <Button size="sm" variant="secondary" disabled={change.isPending} onClick={async () => {
              if (!vpn.is_enabled || await confirmAction('Turn off the VPN? Devices that TOD reaches through it may become unreachable.', vpn.subnet, 'Turn off'))
                change.mutate({ run: () => vpnApi.updateConfig(tenantId, { is_enabled: !vpn.is_enabled }), done: vpn.is_enabled ? 'VPN turned off' : 'VPN turned on' })
            }}>{vpn.is_enabled ? 'Turn off' : 'Turn on'}</Button>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3.5">
          <div className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
            <p className="font-medium">Server address</p>
            <p className={vpn.endpoint ? 'mt-0.5 text-text-secondary' : 'mt-0.5 text-warning'}>{vpn.endpoint || 'Not set, so routers have nowhere to connect to'}</p>
          </div>
          {writable && <Button size="sm" variant="secondary" aria-label="Change server address" onClick={() => setAddressing(true)}>Change</Button>}
        </div>
      </div>

      <section className="mt-8 text-sm" aria-labelledby="vpn-routers">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 id="vpn-routers" className="text-base font-semibold">Routers</h2>
          {writable && <Button onClick={() => setAdding(true)}>Add router</Button>}
        </div>
        {peers.isError && <NotRead query={peers} what="routers" />}
        {peers.isPending ? <p role="status" className="text-text-secondary">Loading routers…</p>
          : peers.data && (routers.length ? (
            <Peers peers={routers} connected={connected} tenantId={tenantId} busy={change.isPending} onCommands={setCommandsFor}
              onRemove={async p => {
                if (await confirmAction(`Remove ${p.device_hostname} from the VPN? Devices behind it may become unreachable.`, p.assigned_ip, 'Remove'))
                  change.mutate({ run: () => vpnApi.removePeer(tenantId, p.id), done: 'Router removed from the VPN' })
              }} />
          ) : <p className="text-text-secondary">No routers yet. Add one, then run the commands TOD gives you on it.</p>)}
      </section>

      {isTenantAdmin(user) && routers.length > 0 && <div className="mt-8"><Downstream tenant={tenantId} peers={routers} /></div>}

      {writable && (
        <Button variant="ghost" className="-ml-4 mt-8 text-error" disabled={change.isPending} onClick={async () => {
          if (await confirmAction('Delete the VPN and remove every router from it? Devices reached through it may become unreachable. This can’t be undone.', vpn.subnet, 'Delete VPN'))
            change.mutate({ run: () => vpnApi.deleteConfig(tenantId), done: 'VPN deleted' })
        }}>Delete VPN…</Button>
      )}

      {addressing && <ServerAddress tenantId={tenantId} vpn={vpn} onClose={() => setAddressing(false)} />}
      {adding && (
        <AddRouter tenantId={tenantId} taken={new Set(routers.map(p => p.device_id))} onClose={added => {
          setAdding(false)
          if (added && isTenantAdmin(user)) setCommandsFor(added)
        }} />
      )}
      {commandsFor && <SetupCommands tenantId={tenantId} peer={commandsFor} onClose={() => setCommandsFor(undefined)} />}
    </>
  )
}

function Peers({ peers, connected, tenantId, busy, onCommands, onRemove }: {
  peers: VpnPeerResponse[]
  connected: (p: VpnPeerResponse) => boolean
  tenantId: string
  busy: boolean
  onCommands: (p: VpnPeerResponse) => void
  onRemove: (p: VpnPeerResponse) => void
}) {
  const { user } = useAuth()
  const [term, setTerm] = useState('')
  const found = peers.filter(p => `${p.device_hostname} ${p.device_ip} ${p.assigned_ip}`.toLowerCase().includes(term.trim().toLowerCase()))
  return (
    <>
      {peers.length > 10 && (
        <Input type="search" aria-label="Find a router on the VPN" placeholder="Name or address" className="mb-3 max-w-80" value={term} onChange={e => setTerm(e.target.value)} />
      )}
      {found.length ? (
        <ul className={list}>
          {found.slice(0, SHOWN).map(p => (
            <li key={p.id} className="grid items-center gap-x-6 gap-y-2 px-6 py-3 sm:grid-cols-[minmax(0,1fr)_8rem_15rem_auto]">
              <span className="min-w-0 font-medium [overflow-wrap:anywhere]">
                <DeviceLink tenantId={tenantId} deviceId={p.device_id}>{p.device_hostname}</DeviceLink>
              </span>
              <span className="tabular-nums text-text-secondary">{p.assigned_ip.split('/')[0]}</span>
              <span className={connected(p) ? 'text-success' : 'text-warning'}>
                {connected(p) ? 'Connected' : p.last_handshake ? 'Last seen ' + formatDateTime(p.last_handshake) : 'Never connected'}
              </span>
              <span className="flex gap-1 empty:hidden">
                {isTenantAdmin(user) && <Button size="sm" variant="ghost" aria-label={'Setup commands for ' + p.device_hostname} onClick={() => onCommands(p)}>Setup</Button>}
                {canWrite(user) && <Button size="sm" variant="ghost" aria-label={`Remove ${p.device_hostname} from VPN`} disabled={busy} onClick={() => onRemove(p)}>Remove</Button>}
              </span>
            </li>
          ))}
        </ul>
      ) : <p className="text-text-secondary">No router matches.</p>}
      {found.length > SHOWN && <p className="mt-3 text-text-muted">Showing {SHOWN} of {found.length}. Type part of a name to find the others.</p>}
    </>
  )
}

function ServerAddress({ tenantId, vpn, onClose }: { tenantId: string; vpn: VpnConfigResponse; onClose: () => void }) {
  const client = useQueryClient()
  const [address, setAddress] = useState(vpn.endpoint ?? '')
  const save = useMutation({
    mutationFn: () => vpnApi.updateConfig(tenantId, { endpoint: address.trim() }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['vpn-config', tenantId] })
      toast({ title: 'Server address saved' })
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={open => !open && !save.isPending && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Change server address</DialogTitle>
          <DialogDescription>Where routers find TOD. Routers already set up keep the old address until you change it on them.</DialogDescription>
        </DialogHeader>
        <form className="space-y-5 text-sm" onSubmit={e => { e.preventDefault(); save.mutate() }}>
          <div>
            <Label htmlFor="vpn-address">Server address</Label>
            <Input id="vpn-address" className="mt-2" required autoComplete="off" placeholder="vpn.example.net:51820" value={address} onChange={e => setAddress(e.target.value)} />
            <p className="mt-2 text-text-secondary">A public name or IPv4 address. The port is 51820 unless you add another.</p>
          </div>
          {save.isError && <p role="alert" className="text-error">{getErrorMessage(save.error, 'The address was not saved.')}</p>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" disabled={save.isPending} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending || !address.trim()}>{save.isPending ? 'Saving…' : 'Save'}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function AddRouter({ tenantId, taken, onClose }: { tenantId: string; taken: Set<string>; onClose: (added?: VpnPeerResponse) => void }) {
  const client = useQueryClient()
  const [term, setTerm] = useState('')
  const fleet = useQuery({ queryKey: ['agent-inventory', tenantId], queryFn: () => metricsApi.inventory(tenantId), retry: false })
  const add = useMutation({
    mutationFn: (id: string) => vpnApi.addPeer(tenantId, id),
    onSuccess: peer => {
      for (const key of ['vpn-config', 'vpn-peers']) void client.invalidateQueries({ queryKey: [key, tenantId] })
      toast({ title: peer.device_hostname + ' added to the VPN' })
      onClose(peer)
    },
  })
  const free = fleet.data?.filter(d => d.device_type === 'routeros' && !taken.has(d.id)) ?? []
  const found = free.filter(d => `${d.hostname} ${d.ip_address}`.toLowerCase().includes(term.trim().toLowerCase()))
  return (
    <Dialog open onOpenChange={open => !open && !add.isPending && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Add router</DialogTitle>
          <DialogDescription>Choose a RouterOS router TOD already has. For a new one, use Add device and its VPN tab.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3 text-sm">
          {add.isError && <p role="alert" className="text-error">{getErrorMessage(add.error, 'The router was not added.')}</p>}
          {fleet.isError && !fleet.data ? <NotRead query={fleet} what="routers" />
            : !fleet.data ? <p role="status" className="text-text-secondary">Loading routers…</p>
              : !free.length ? <p className="text-text-secondary">Every RouterOS router is on the VPN.</p> : (
                <>
                  <Input type="search" aria-label="Find a router" placeholder="Name or address" value={term} onChange={e => setTerm(e.target.value)} />
                  <ul className="max-h-80 divide-y divide-border-subtle overflow-y-auto border-y border-border-subtle">
                    {found.slice(0, SHOWN).map(d => (
                      <li key={d.id} className="flex items-center gap-4 py-2 pr-3">
                        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{d.hostname}</span>
                        <span className="tabular-nums text-text-secondary">{d.ip_address}</span>
                        <Button size="sm" variant="secondary" aria-label={'Add ' + d.hostname} disabled={add.isPending} onClick={() => add.mutate(d.id)}>
                          {add.isPending && add.variables === d.id ? 'Adding…' : 'Add'}
                        </Button>
                      </li>
                    ))}
                  </ul>
                  {!found.length && <p className="text-text-secondary">No router matches.</p>}
                  {found.length > SHOWN && <p className="text-text-muted">Showing {SHOWN} of {found.length}. Type part of a name to find the others.</p>}
                </>
              )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

function SetupCommands({ tenantId, peer, onClose }: { tenantId: string; peer: VpnPeerResponse; onClose: () => void }) {
  // The answer holds the router's private key, and TOD records each time it is read.
  const setup = useQuery({
    queryKey: ['vpn-peer-config', tenantId, peer.id],
    queryFn: () => vpnApi.getPeerConfig(tenantId, peer.id),
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  })
  return (
    <Dialog open onOpenChange={open => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Connect {peer.device_hostname}</DialogTitle>
          <DialogDescription>Run these once in the router’s terminal. They hold its private key, and TOD records who opened them.</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 text-sm">
          {setup.isError ? <NotRead query={setup} what="commands" /> : !setup.data ? <p role="status" className="text-text-secondary">Loading commands…</p> : (
            <>
              {setup.data.server_endpoint.startsWith('YOUR_SERVER_IP') && (
                <p role="alert" className="text-warning">The VPN has no server address yet, so these will not connect. Set it first, then open this again.</p>
              )}
              <Commands lines={setup.data.routeros_commands} />
            </>
          )}
          <div className="flex justify-end"><Button variant="secondary" onClick={onClose}>Done</Button></div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
