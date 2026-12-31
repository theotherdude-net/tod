import { useState } from 'react'
import { Input } from '@/components/ui/input'
import { useAuth, isSuperAdmin } from '@/lib/auth'
import { flowCommands, routerCommands } from '@/lib/routerSetup'

export function RouterSetupHelp() {
  const { user } = useAuth()
  const [address, setAddress] = useState('')
  const [port, setPort] = useState('514')
  const commands = routerCommands(address.trim(), Number(port))
  const flows = commands && flowCommands(address.trim(), 2055)
  return (
    <details className="rounded-lg border border-border bg-panel px-6 py-3.5">
      <summary className="cursor-pointer font-medium">RouterOS setup commands</summary>
      <p className="mt-2 text-sm text-text-secondary">
        Use the central collector address the router can reach. Review each RouterOS 7 command before running it in
        WinBox. TOD does not change the router. Keep existing trap targets and avoid duplicate logging rules.
        Traps use UDP 162. TOD does not check or store the trap community.
        When data arrives, check the sender address, then{' '}
        {isSuperAdmin(user) ? 'assign the sender above' : 'ask a TOD administrator to assign the sender'}.
      </p>
      <div className="mt-3 flex flex-wrap gap-3">
        <label className="text-sm">
          Address the router sends to
          <Input value={address} onChange={(e) => setAddress(e.target.value)} inputMode="text" autoComplete="off" className="mt-1 w-64 font-mono" />
        </label>
        <label className="text-sm">
          Syslog port
          <Input value={port} onChange={(e) => setPort(e.target.value)} inputMode="numeric" className="mt-1 w-24 font-mono" />
        </label>
      </div>
      {commands && flows ? (
        <>
          <textarea
            aria-label="Commands"
            readOnly
            rows={commands.length + 1}
            value={commands.join('\n')}
            className="mt-3 w-full resize-y rounded border border-border-default bg-transparent p-2 font-mono text-xs"
          />
          <p className="mt-3 text-sm text-text-secondary">
            These commands export IPFIX on UDP 2055 for all interfaces, with one-minute updates for long flows.
            Check existing targets first. FastTrack packets bypass Traffic Flow. MikroTik documents that traffic forwarded in hardware is not exported.
            RouterOS reports sampling rates in IPFIX and NetFlow v9. Its NetFlow v5 exports omit the rate.
          </p>
          <textarea
            aria-label="Flow export commands"
            readOnly
            rows={flows.length + 1}
            value={flows.join('\n')}
            className="mt-2 w-full resize-y rounded border border-border-default bg-transparent p-2 font-mono text-xs"
          />
        </>
      ) : (
        (address.trim() || port !== '514') && (
          <p role="alert" className="mt-2 text-sm text-warning">
            {routerCommands(address.trim(), 514) ? 'Enter a port from 1 to 65535.' : 'Enter one IPv4 or IPv6 address.'}
          </p>
        )
      )}
    </details>
  )
}
