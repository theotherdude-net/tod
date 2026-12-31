import { useState, useEffect, useCallback, useId, useRef } from 'react'
import { Link } from '@tanstack/react-router'
import { devicesApi } from '@/lib/api'
import type { DeviceConnectionTestResponse, DeviceResponse } from '@/lib/api'
import { useAuth, canDelete } from '@/lib/auth'
import { formatDateTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { CONNECTION_REASONS, CONNECTION_STAGES } from '@/components/fleet/connectionReasons'

const POLL_INTERVAL = 2000
const POLL_TIMEOUT = 120000

type Tested =
  | { state: 'running' }
  | { state: 'answered'; result: DeviceConnectionTestResponse }
  | { state: 'not-run'; detail: string | null }

/** One connection test in words: how far it got, what was observed, what to check. */
function ConnectionTestResult({ tested }: { tested: Tested }) {
  if (tested.state === 'running') return <p>Testing the connection…</p>
  if (tested.state === 'not-run')
    return (
      <>
        <p>The connection test could not be run.</p>
        {tested.detail && <p className="text-text-secondary">{tested.detail}</p>}
      </>
    )
  const { stage, reason, message } = tested.result
  const known = CONNECTION_REASONS[reason]
  return (
    <>
      <p>Stage reached: {CONNECTION_STAGES[stage] ?? stage}</p>
      {known && <p className="font-medium">{known.words}</p>}
      <p className="text-text-secondary">{message}</p>
      {known && (
        <p>
          {reason !== 'ok' && <span className="text-text-secondary">What to check: </span>}
          <span>{known.next}</span>
        </p>
      )}
    </>
  )
}

/** Runs the connection test for one saved device when asked, and holds its latest answer. */
function useConnectionTest(tenantId: string, deviceId: string) {
  const [tested, setTested] = useState<Tested | null>(null)
  const run = useCallback(async () => {
    setTested({ state: 'running' })
    try {
      setTested({ state: 'answered', result: await devicesApi.testConnection(tenantId, deviceId) })
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      setTested({ state: 'not-run', detail: typeof detail === 'string' ? detail : null })
    }
  }, [tenantId, deviceId])
  return { tested, run }
}

interface Props {
  tenantId: string
  deviceId: string
  /** Interfaces chosen from discovery before an SNMP device was saved. Leave out when it did not run. */
  discovered?: number
  /** Leaving the step, whether or not a poll was seen. */
  onComplete: () => void
  /** After the device was removed here. */
  onRemoved?: () => void
  doneLabel?: string
}

/**
 * What is known about a device that has just been saved: one connection test, then the wait
 * for the poller's first successful report. Asks only while it is on screen in a visible tab.
 */
export function VerifyConnectivityStep({
  tenantId,
  deviceId,
  discovered,
  onComplete,
  onRemoved = onComplete,
  doneLabel = 'Done',
}: Props) {
  const { user } = useAuth()
  const ids = useId()
  const [device, setDevice] = useState<DeviceResponse | null>(null)
  const [status, setStatus] = useState<'polling' | 'online' | 'timeout'>('polling')
  const [removal, setRemoval] = useState('')
  const [unread, setUnread] = useState<string | null>(null)
  const ended = useRef(false)
  const { tested, run: runTest } = useConnectionTest(tenantId, deviceId)
  const heading = useRef<HTMLHeadingElement>(null)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const cleanup = useCallback(() => {
    if (intervalRef.current) {
      clearInterval(intervalRef.current)
      intervalRef.current = null
    }
    if (timeoutRef.current) {
      clearTimeout(timeoutRef.current)
      timeoutRef.current = null
    }
  }, [])

  const startPolling = useCallback(() => {
    setStatus('polling')
    ended.current = false
    cleanup()

    const poll = async () => {
      try {
        const answer = await devicesApi.get(tenantId, deviceId)
        setDevice(answer)
        setUnread(null)
        // The handshake made when a router is added also marks it online. Only the poller
        // sets the time of last contact, so both are needed before a poll is counted.
        if (answer.status === 'online' && answer.last_seen) {
          cleanup()
          ended.current = true
          setStatus('online')
        }
      } catch (err) {
        // A failed read says nothing about the device. Keep waiting, and say what was answered.
        const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
        setUnread(typeof detail === 'string' ? detail : '')
      }
    }

    // Poll immediately then on interval
    void poll()
    intervalRef.current = setInterval(() => void poll(), POLL_INTERVAL)

    // Timeout after POLL_TIMEOUT ms
    timeoutRef.current = setTimeout(() => {
      if (intervalRef.current) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
      ended.current = true
      setStatus((prev) => (prev === 'polling' ? 'timeout' : prev))
    }, POLL_TIMEOUT)
  }, [tenantId, deviceId, cleanup])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    startPolling()
    // A hidden tab stops asking. Coming back starts the wait again unless it had ended.
    const seen = () => {
      if (document.hidden) cleanup()
      else if (!ended.current && !intervalRef.current) startPolling()
    }
    document.addEventListener('visibilitychange', seen)
    return () => {
      document.removeEventListener('visibilitychange', seen)
      cleanup()
    }
  }, [startPolling, cleanup])

  const routeros = device?.device_type === 'routeros'
  const known = device !== null
  // One test per device shown, once it is known to be a RouterOS device.
  useEffect(() => {
    if (routeros) void runTest()
  }, [routeros, runTest])

  useEffect(() => {
    if (known) heading.current?.focus()
  }, [known])

  async function remove() {
    if (!device) return
    if (!(await confirmAction('Remove ' + device.hostname + ' from TOD? Its saved settings are deleted.')))
      return
    setRemoval('')
    try {
      await devicesApi.delete(tenantId, deviceId)
      onRemoved()
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      setRemoval(typeof detail === 'string' ? detail : 'The device was not removed.')
    }
  }

  if (!device)
    return unread === null ? (
      <p role="status">Reading the saved device…</p>
    ) : (
      <div className="space-y-3 text-sm">
        <p role="alert">The saved device could not be read. {unread}</p>
        <div className="flex justify-end">
          <Button size="sm" variant="ghost" onClick={onComplete}>
            Close
          </Button>
        </div>
      </div>
    )

  return (
    <section aria-labelledby={ids + 'device'} className="space-y-4 text-sm">
      <div>
        <h3
          id={ids + 'device'}
          ref={heading}
          tabIndex={-1}
          className="text-base font-semibold focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {device.hostname} · {device.ip_address}
        </h3>
        <p className="text-text-secondary">
          Saved. TOD keeps trying to poll it whatever this page shows.
        </p>
      </div>

      <div role="group" aria-labelledby={ids + 'test'} className="space-y-1">
        <h4 id={ids + 'test'} className="font-medium">
          Connection test
        </h4>
        {routeros ? (
          tested && <ConnectionTestResult tested={tested} />
        ) : discovered === undefined ? (
          <p>
            Not tested. Interface discovery is the test for an SNMP device and it was not run
            before saving.
          </p>
        ) : (
          <p>
            The device answered interface discovery before it was saved. {discovered} interface
            {discovered === 1 ? '' : 's'} selected.
          </p>
        )}
      </div>

      <div className="space-y-1">
        <h4 className="font-medium">First poll</h4>
        <div role="status" className="space-y-1">
          {status === 'online' ? (
            <p>First successful poll at {formatDateTime(device.last_seen)}</p>
          ) : status === 'polling' ? (
            <p>
              {device.status === 'online' && !device.last_seen
                ? 'Connected when added. Waiting for the first poll.'
                : 'Waiting for the first successful poll. This usually takes one to two minutes.'}
            </p>
          ) : (
            <>
              <p>No successful poll after two minutes of waiting.</p>
              <p>
                {device.status === 'offline'
                  ? 'The poller reports the device offline.'
                  : device.last_seen
                    ? 'The device is recorded as ' + device.status + '.'
                    : 'The poller has not reported on this device yet.'}
                {device.last_seen &&
                  ' Time of last contact on record: ' + formatDateTime(device.last_seen) + '.'}
              </p>
            </>
          )}
        </div>
        {status === 'online' && (
          <Link to="/" search={{ device: device.id }} className="text-accent underline">
            Open {device.hostname} on Overview
          </Link>
        )}
      </div>

      {status === 'timeout' && !canDelete(user) && (
        <p className="text-text-secondary">Only an administrator can remove a device.</p>
      )}
      {removal && (
        <p role="alert" className="text-error">
          {removal}
        </p>
      )}

      <div className="flex flex-wrap justify-end gap-2 pt-2">
        {status === 'timeout' && canDelete(user) && (
          <Button variant="ghost" size="sm" onClick={() => void remove()}>
            Remove device
          </Button>
        )}
        {status !== 'online' &&
          (routeros
            ? (status === 'timeout' ||
                tested?.state === 'not-run' ||
                (tested?.state === 'answered' && !tested.result.ok)) && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    void runTest()
                    if (status === 'timeout') startPolling()
                  }}
                >
                  Test again
                </Button>
              )
            : status === 'timeout' && (
                <Button variant="outline" size="sm" onClick={startPolling}>
                  Wait longer
                </Button>
              ))}
        <Button size="sm" variant={status === 'online' ? 'default' : 'ghost'} onClick={onComplete}>
          {status === 'online' ? doneLabel : 'Finish later'}
        </Button>
      </div>
    </section>
  )
}

export interface AddedDevice {
  /** Empty when the server did not save it. */
  id: string | null
  hostname: string | null
  ip_address: string
  /** Only RouterOS devices have a connection test. */
  routeros: boolean
  /** The server's reason for not saving it. */
  error: string | null
}

function AddedRow({ tenantId, device }: { tenantId: string; device: AddedDevice }) {
  const { tested, run } = useConnectionTest(tenantId, device.id ?? '')
  const name = device.hostname ? device.hostname + ' · ' + device.ip_address : device.ip_address
  return (
    <li className="space-y-1 border-b border-border py-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>
          <span className="font-medium [overflow-wrap:anywhere]">{name}</span>{' '}
          <span className={device.id ? 'text-text-secondary' : 'text-error'}>
            {device.id ? 'Saved. Not polled yet.' : 'Not saved. ' + (device.error ?? '')}
          </span>
        </span>
        {device.id && device.routeros && tested?.state !== 'running' && (
          <Button
            variant="outline"
            size="sm"
            aria-label={'Test ' + (device.hostname ?? device.ip_address)}
            onClick={() => void run()}
          >
            Test
          </Button>
        )}
      </div>
      {tested && (
        <div role="status" className="space-y-1">
          <ConnectionTestResult tested={tested} />
        </div>
      )}
    </li>
  )
}

/**
 * Several devices added in one go. Nothing is tested or asked for here until the operator
 * presses Test on a row.
 */
export function AddedDevices({
  tenantId,
  devices,
  onComplete,
  doneLabel = 'Done',
}: {
  tenantId: string
  devices: AddedDevice[]
  onComplete: () => void
  doneLabel?: string
}) {
  const ids = useId()
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => heading.current?.focus(), [])
  const saved = devices.filter((d) => d.id).length
  return (
    <section aria-labelledby={ids} className="space-y-3 text-sm">
      <div>
        <h3
          id={ids}
          ref={heading}
          tabIndex={-1}
          className="text-base font-semibold focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Devices from this add
        </h3>
        <p className="text-text-secondary">
          {saved} of {devices.length} saved. TOD polls each saved device on the poller’s next
          round. No connection test has been run for them.
        </p>
      </div>
      <ul aria-labelledby={ids} className="max-h-[50dvh] overflow-y-auto">
        {devices.map((d) => (
          <AddedRow key={d.id ?? d.ip_address} tenantId={tenantId} device={d} />
        ))}
      </ul>
      <div className="flex justify-end pt-2">
        <Button size="sm" onClick={onComplete}>
          {doneLabel}
        </Button>
      </div>
    </section>
  )
}
