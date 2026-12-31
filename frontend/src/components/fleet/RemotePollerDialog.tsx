import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { RouterChoice } from '@/components/operations/RouterChoice'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { api, type InventoryDevice } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'
import { counted } from '@/lib/utils'
import type { PollerPlatform } from '@/lib/pollerPlatforms'
import { InstallStep, RemoteInstaller } from './RemoteInstaller'

/** The server's limit for one remote poller. */
const MOST = 100

export type Agent = {
  id: string
  label: string
  state: string
  interval_seconds: number
  checks: string[]
  targets: Record<string, string>
  last_seen: string | null
  queued: number
  dropped: number
  invalid: number
  agent_version: string | null
  results: {
    subject: string
    observed_at: string
    payload: { state: string; output?: string }
  }[]
}
export type Edit = { kind: 'enroll' } | { kind: 'assign' | 'add' | 'revoke'; agent: Agent }

function hostFile(id: string, address: string, platform: PollerPlatform) {
  const windows = platform === 'windows-x64'
  const dir = windows ? '%LOCALAPPDATA%\\TOD-Agent' : '/var/lib/tod-agent'
  try {
    const origin = new URL(address)
    if (
      origin.protocol !== 'https:' ||
      origin.username ||
      origin.password ||
      origin.pathname !== '/' ||
      /[?#]/.test(address)
    )
      return null
    return (
      JSON.stringify(
        {
          managed: true,
          id,
          origin: origin.origin,
          state_dir: dir,
          token_file: dir + (windows ? '\\' : '/') + id + '.token',
          snmp: {},
          checks: {},
        },
        null,
        2,
      ) + '\n'
    )
  } catch {
    return null
  }
}

export function RemotePollerDialog({
  agents,
  edit,
  tenant,
  devices,
  reload,
  close,
}: {
  agents?: Agent[]
  edit: Edit
  tenant: string
  devices?: InventoryDevice[]
  /** Present when the device list failed to load. */
  reload?: () => void
  close: () => void
}) {
  const agent = 'agent' in edit ? edit.agent : undefined
  const [selected, setSelected] = useState(() => new Set(Object.keys(agent?.targets ?? {})))
  const [checks, setChecks] = useState(agent?.checks.join(', ') ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [pair, setPair] = useState<{ id: string; code: string }>()
  const client = useQueryClient()
  const [copyStatus, setCopyStatus] = useState('')
  const [address, setAddress] = useState(() =>
    location.protocol === 'https:' ? location.origin : '',
  )
  const [platform, setPlatform] = useState<PollerPlatform>('linux-x64')
  const config = pair && hostFile(pair.id, address, platform)
  const pairState = pair && agents?.find((a) => a.id === pair.id)?.state
  const title = {
    enroll: 'Enroll remote poller',
    assign: 'Assignments',
    revoke: 'Revoke remote poller',
    add: 'Add remote device',
  }[edit.kind]
  const missing = devices ? [...selected].filter((id) => !devices.some((d) => d.id === id)) : []
  const tooMany = selected.size > MOST
  const insecure = edit.kind === 'enroll' && !window.isSecureContext
  const url = '/api/tenants/' + tenant + '/agents' + (agent ? '/' + agent.id : '')
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) close()
      }}
    >
      <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{pair ? 'Pair the remote host' : title}</DialogTitle>
          <DialogDescription>
            {agent?.label ??
              'Use one remote poller per remote installation. The host must trust your TOD HTTPS certificate.'}
          </DialogDescription>
        </DialogHeader>
        {insecure ? (
          <p>Open TOD over HTTPS or through a localhost tunnel to issue a pairing code.</p>
        ) : pair ? (
          <div className="space-y-4 text-sm">
            {pairState === 'Expired' || pairState === 'Revoked' ? (
              <p role="status">
                This enrollment is {pairState.toLowerCase()}. Enroll the remote poller again for a
                new code and file.
              </p>
            ) : (
              <>
                {pairState && pairState !== 'Pending' ? (
                  <p role="status" className="font-semibold">
                    {pairState === 'Connected'
                      ? 'Remote poller paired successfully.'
                      : 'Remote poller status · ' + pairState}
                  </p>
                ) : (
                  <>
                    <div className="space-y-2">
                      <h3 className="font-semibold">1. Prepare the host file</h3>
                      <label className="block">
                        TOD HTTPS address
                        <Input
                          type="url"
                          className="mt-1"
                          value={address}
                          onChange={(e) => setAddress(e.target.value)}
                          placeholder="https://tod.example.org"
                          autoComplete="off"
                          spellCheck={false}
                        />
                      </label>
                      {config ? (
                        <div className="flex flex-wrap items-center gap-3">
                          <Button asChild size="sm" variant="secondary">
                            <a
                              href={
                                'data:application/json;charset=utf-8,' + encodeURIComponent(config)
                              }
                              download="agent.json"
                            >
                              Download agent.json
                            </a>
                          </Button>
                          <details className="min-w-0">
                            <summary className="cursor-pointer text-accent">View file</summary>
                            <pre className="mt-2 whitespace-pre-wrap break-all font-mono text-xs">
                              {config}
                            </pre>
                          </details>
                        </div>
                      ) : (
                        <p role="status" className="text-warning">
                          Use the HTTPS address the remote host can reach, without a path or sign-in
                          details.
                        </p>
                      )}
                      <p className="text-text-secondary">
                        Transfer this file to the remote host. Leave it unchanged for setup.
                      </p>
                    </div>
                    <section className="space-y-2 rounded-lg bg-elevated p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="font-semibold">One-time pairing code</h3>
                        <Button
                          type="button"
                          size="sm"
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(pair.code)
                              setCopyStatus('Copied. Paste at the pairing prompt.')
                            } catch {
                              setCopyStatus('Select the code and copy it manually.')
                            }
                          }}
                        >
                          Copy code
                        </Button>
                      </div>
                      <code data-private className="block break-all select-all font-mono text-base">
                        {pair.code}
                      </code>
                      {copyStatus && <p role="status">{copyStatus}</p>}
                      <p>Valid for 10 minutes. Closing hides the code permanently.</p>
                    </section>
                    <InstallStep platform={platform} />
                  </>
                )}
                <div className="space-y-2">
                  <h3 className="font-semibold">
                    {!pairState || pairState === 'Pending' ? '3. ' : ''}Check last contact
                  </h3>
                  <p>
                    Look for <strong>Connected</strong> under <strong>Remote pollers</strong>.
                    Approve devices on the host before expecting readings.
                  </p>
                  <details>
                    <summary className="cursor-pointer text-accent">
                      Manual pairing and testing
                    </summary>
                    <p className="mt-2">
                      For a manual install, run the remote poller (the TOD agent program) as its own
                      account. Stop any running copy first.
                    </p>
                    <div className="mt-2 grid gap-1 break-all font-mono text-xs">
                      {platform === 'windows-x64' ? (
                        <>
                          {(!pairState || pairState === 'Pending') && (
                            <code>.\tod-agent.exe .\agent.json --pair</code>
                          )}
                          <code>.\tod-agent.exe .\agent.json --once</code>
                          <code>.\tod-agent.exe .\agent.json</code>
                        </>
                      ) : (
                        <>
                          {(!pairState || pairState === 'Pending') && (
                            <code>tod-agent agent.json --pair</code>
                          )}
                          <code>tod-agent agent.json --once</code>
                          <code>tod-agent agent.json</code>
                        </>
                      )}
                    </div>
                  </details>
                </div>
              </>
            )}
            <Button onClick={close}>Done</Button>
          </div>
        ) : (
          <form
            className="space-y-4 text-sm"
            onSubmit={async (e) => {
              e.preventDefault()
              const data = new FormData(e.currentTarget)
              const tasks = {
                devices: [...selected],
                checks: checks.split(/[,\s]+/).filter(Boolean),
              }
              setBusy(true)
              setError('')
              try {
                if (edit.kind === 'enroll')
                  setPair(
                    (
                      await api.post(url, {
                        label: data.get('label'),
                        interval: Number(data.get('interval')),
                        ...tasks,
                      })
                    ).data,
                  )
                else if (edit.kind === 'assign') await api.put(url, tasks)
                else if (edit.kind === 'add')
                  await api.post(url + '/devices', {
                    hostname: data.get('hostname'),
                    address: data.get('address'),
                  })
                else await api.delete(url)
                for (const key of [
                  'agents',
                  'agent-inventory',
                  'fleet-summary',
                  'integration-health',
                  'devices',
                ])
                  void client.invalidateQueries({ queryKey: [key, tenant] })
                if (edit.kind !== 'enroll') close()
              } catch (err) {
                setError(getErrorMessage(err, 'Unable to save. Check the fields and try again.'))
              } finally {
                setBusy(false)
              }
            }}
          >
            {edit.kind === 'enroll' && (
              <>
                <RemoteInstaller platform={platform} change={setPlatform} />
                <label className="block">
                  Site label
                  <Input
                    className="mt-2"
                    required
                    maxLength={100}
                    pattern={String.raw`.*\S.*`}
                    name="label"
                  />
                </label>
                <label className="block">
                  Poll interval in seconds
                  <Input
                    className="mt-2"
                    name="interval"
                    required
                    type="number"
                    min={30}
                    max={3600}
                    defaultValue={60}
                  />
                </label>
              </>
            )}
            {edit.kind === 'revoke' ? (
              <p>
                This permanently disables the remote poller’s key. Readings already collected stay.
              </p>
            ) : edit.kind === 'add' ? (
              <>
                <label className="block">
                  Hostname
                  <Input required className="mt-2" name="hostname" maxLength={100} />
                </label>
                <label className="block">
                  Remote IP address
                  <Input required className="mt-2" name="address" />
                </label>
                <p>
                  Add the same address and SNMP collection template on the remote poller's host.
                </p>
              </>
            ) : (
              <>
                <fieldset>
                  <legend className="font-medium">SNMP devices</legend>
                  <p className="mb-3 mt-1 text-text-secondary">
                    Only addresses approved on the host are polled. You can add devices after
                    pairing.
                  </p>
                  {devices ? (
                    <RouterChoice
                      devices={devices}
                      selected={selected}
                      onChange={setSelected}
                      hideStatus
                    />
                  ) : reload ? (
                    <p role="alert">
                      Devices could not be loaded.{' '}
                      <Button type="button" size="sm" variant="secondary" onClick={reload}>
                        Try again
                      </Button>
                    </p>
                  ) : (
                    <p role="status">Loading devices…</p>
                  )}
                  {missing.length > 0 && (
                    <p className="mt-3">
                      {counted(missing.length, 'assigned device is', 'assigned devices are')} no
                      longer in TOD.{' '}
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          setSelected(new Set([...selected].filter((id) => !missing.includes(id))))
                        }
                      >
                        Remove
                      </Button>
                    </p>
                  )}
                  {tooMany && (
                    <p role="alert" className="mt-3 text-error">
                      A remote poller takes up to {MOST} devices.
                    </p>
                  )}
                </fieldset>
                <label className="block">
                  Nagios check names, separated by commas
                  <Input
                    className="mt-2"
                    value={checks}
                    onChange={(e) => setChecks(e.target.value)}
                  />
                </label>
              </>
            )}
            {error && (
              <p role="alert" className="text-error">
                {error}
              </p>
            )}
            <Button
              disabled={busy || tooMany}
              variant={edit.kind === 'revoke' ? 'destructive' : 'default'}
            >
              {busy
                ? 'Saving…'
                : edit.kind === 'enroll'
                  ? 'Generate pairing code'
                  : title === 'Assignments'
                    ? 'Save assignments'
                    : title}
            </Button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
