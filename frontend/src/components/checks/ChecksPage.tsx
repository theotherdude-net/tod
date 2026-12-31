import { DevicePicker } from '@/components/ui/device-picker'
import { Fragment, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, HelpCircle, MinusCircle, XCircle } from 'lucide-react'
import { metricsApi } from '@/lib/api'
import { useAuth, isSuperAdmin, isTenantAdmin } from '@/lib/auth'
import { checksApi, KINDS, type Check, type CheckBody, type Kind, type Latest, type Place, type PlaceVerdict } from '@/lib/checksApi'
import { useUIStore } from '@/lib/store'
import { formatDateTime } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { getErrorMessage } from '@/lib/errors'
import { DeviceLink } from '@/components/ui/device-link'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { NativeSelect } from '@/components/ui/native-select'
import { PageHeader } from '@/components/ui/page-header'

const KIND: Record<Kind, string> = {
  ping: 'Ping', traceroute: 'Traceroute', dns: 'DNS', http: 'HTTP', tcp: 'TCP', certificate: 'Certificate',
}
// Worst first. The word carries the state; the symbol and colour repeat it.
const STATES = {
  failing: ['Failing', XCircle, 'text-error'],
  partial: ['Partial', AlertTriangle, 'text-warning'],
  unknown: ['Unknown', HelpCircle, 'text-text-secondary'],
  passing: ['Passing', CheckCircle2, 'text-success'],
  off: ['Off', MinusCircle, 'text-text-muted'],
} as const
const ORDER = Object.keys(STATES)
const RESULT: Record<Latest, string> = {
  ok: 'Passed',
  fail: 'Failed',
  error: 'Could not run from here',
  unsupported: 'This place cannot run this kind',
}
const RECORDS = ['A', 'AAAA', 'CNAME', 'MX', 'NS', 'TXT', 'SOA', 'PTR']
const head = 'px-3 py-2 text-left font-normal text-text-muted'
// On a phone each row reads as a card, its cells one under another.
const card = 'px-3 py-3 first:pl-6 last:pr-6 max-md:block max-md:px-6 max-md:py-1'
const NO_ANSWER = 'TOD did not answer. The change may not have been saved. Try again.'
type Device = { id: string; hostname: string; ip_address: string }

const state = (c: Check) => c.verdict?.state ?? 'off'
const ms = (n: number | null) => (n == null ? '—' : Math.round(n) + ' ms')

function targetText(c: Check) {
  const host = c.port ? (c.target.includes(':') ? '[' + c.target + ']' : c.target) + ':' + c.port : c.target
  if (c.kind === 'dns') return 'DNS ' + (c.options.record ?? 'A') + ' · ' + c.target + ' via ' + c.options.server
  return KIND[c.kind] + ' · ' + host
}

/** A silent place says nothing about the target, so its words never say it failed. */
function placeText(p: PlaceVerdict) {
  if (p.state === 'failing') return 'Failing · ' + p.failures + (p.failures === 1 ? ' failure' : ' failures') + ' in a row'
  if (p.state === 'passing') return 'Passing'
  if (p.latest === 'error' || p.latest === 'unsupported') return RESULT[p.latest]
  return p.at ? 'No result since ' + formatDateTime(p.at) : 'No result yet'
}

function refusal(error: unknown) {
  const response = (error as { response?: { data?: { detail?: unknown } } }).response
  if (!response) return NO_ANSWER
  const detail = response.data?.detail
  if (typeof detail === 'string') return detail
  // A field the form let through and the server did not.
  const first = Array.isArray(detail) ? (detail[0] as { msg?: unknown })?.msg : undefined
  return typeof first === 'string' ? 'Check the fields: ' + first : 'Unable to save. Check the fields and try again.'
}

/** Service checks for one organization. The server decides every verdict. */
export function ChecksPage() {
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const tenant = isSuperAdmin(user) ? selected : user?.tenant_id
  return (
    <>
      {tenant ? (
        <Checks key={tenant} tenant={tenant} admin={isTenantAdmin(user)} />
      ) : (
        <>
          <PageHeader>Checks</PageHeader>
          <p className="mt-2 text-text-secondary">Choose an organization to see its checks.</p>
        </>
      )}
    </>
  )
}

function Checks({ tenant, admin }: { tenant: string; admin: boolean }) {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())
  const [edit, setEdit] = useState<Check | 'new'>()
  const [doomed, setDoomed] = useState<Check>()
  const checks = useQuery({ queryKey: ['checks', tenant], queryFn: () => checksApi.list(tenant), refetchInterval: 30000 })
  const places = useQuery({ queryKey: ['check-places', tenant], queryFn: () => checksApi.places(tenant) })
  const fleet = useQuery({ queryKey: ['agent-inventory', tenant], queryFn: () => metricsApi.inventory(tenant) })
  const items = [...(checks.data ?? [])].sort(
    (a, b) => ORDER.indexOf(state(a)) - ORDER.indexOf(state(b)) || a.name.localeCompare(b.name) || a.id.localeCompare(b.id),
  )
  const placeName = (id: string | null) => places.data?.find((p) => p.id === id)?.name ?? (id ? 'A removed remote poller' : 'TOD server')
  const toggle = (id: string) =>
    setOpen((before) => {
      const next = new Set(before)
      if (!next.delete(id)) next.add(id)
      return next
    })
  return (
    <>
      <PageHeader>Checks</PageHeader>
      <p className="mt-2 max-w-prose text-text-secondary">Tests of a website, server or name, run from the TOD server or a remote poller. A place that sends no result counts as silent, never as a failure.</p>
      {admin && <Button className="mt-5" onClick={() => setEdit('new')}>Add check</Button>}
      {checks.isError && (
        <div role="alert" className="mt-6 flex flex-wrap items-center gap-3 text-sm">
          <span>
            {checks.data
              ? 'Could not refresh. Showing what TOD reported at ' + formatDateTime(checks.dataUpdatedAt) + '.'
              : 'Checks could not be read. ' + getErrorMessage(checks.error, '')}
          </span>
          <Button size="sm" variant="secondary"
            onClick={() => {
              void checks.refetch()
              if (places.isError) void places.refetch()
            }}
          >
            Retry
          </Button>
        </div>
      )}
      {checks.isLoading ? (
        <p role="status" className="mt-6 text-text-secondary">Loading checks…</p>
      ) : checks.data && !items.length ? (
        <p className="mt-6 text-text-secondary">
          No checks yet.{' '}
          {admin ? 'Add a check to test a service from the TOD server or a remote poller.' : 'An organization administrator can add them.'}
        </p>
      ) : items.length ? (
        <div className="mt-6 overflow-hidden rounded-lg border border-border bg-panel">
          <table aria-label="Checks" className="w-full text-sm max-md:block">
            <thead className="max-md:sr-only">
              <tr>
                {['State', 'Check', 'Kind and target', 'From', 'Last result', 'Actions'].map((name) => (
                  <th key={name} scope="col" className={head + ' first:pl-6 last:pr-6'}>{name === 'Actions' ? <span className="sr-only">Actions</span> : name}</th>
                ))}
              </tr>
            </thead>
            <tbody className="max-md:block">
              {items.map((c) => {
                const [word, Icon, tone] = STATES[state(c)]
                const seen = c.verdict?.places ?? []
                const failing = seen.filter((p) => p.state === 'failing').map((p) => p.name)
                const names = c.verdict
                  ? seen.map((p) => p.name)
                  : [...(c.from_server ? [null] : []), ...c.agents].map(placeName)
                const last = seen.filter((p) => p.at).sort((a, b) => b.at!.localeCompare(a.at!))[0]
                const device = fleet.data?.find((d) => d.id === c.device_id)
                return (
                  <Fragment key={c.id}>
                    <tr className="border-t border-border-subtle align-top max-md:block max-md:py-3">
                      <td className={card + ' whitespace-nowrap'}>
                        <span className={'inline-flex items-center gap-1.5 font-medium ' + tone}>
                          <Icon aria-hidden className="h-4 w-4" />
                          <span>{word}</span>
                        </span>
                        {c.verdict?.since && (
                          <span className="block text-text-muted">since {formatDateTime(c.verdict.since)}</span>
                        )}
                      </td>
                      <th scope="row" className={card + ' text-left font-medium'}>{c.name}</th>
                      <td className={card + ' text-text-secondary [overflow-wrap:anywhere]'}>
                        {targetText(c)}
                        {c.device_id && (
                          <span className="block text-text-muted">
                            Device{' '}
                            <DeviceLink tenantId={tenant} deviceId={c.device_id} className="text-accent hover:underline">
                              {device?.hostname ?? c.device_id}
                            </DeviceLink>
                          </span>
                        )}
                      </td>
                      <td className={card + ' text-text-secondary'}>
                        {failing.length
                          ? 'Failing from ' + failing.join(', ')
                          : names.length > 3
                            ? names.length + ' places'
                            : names.join(', ')}
                      </td>
                      <td className={card + ' tabular-nums text-text-secondary'}>
                        {last ? formatDateTime(last.at) + (last.latency_ms == null ? '' : ' · ' + ms(last.latency_ms)) : 'No result yet'}
                      </td>
                      <td className={card}>
                        <span className="-my-1.5 flex flex-wrap justify-end gap-1 md:flex-nowrap max-md:my-1 max-md:justify-start">
                          <Button size="sm" variant="ghost" aria-label={'Details for ' + c.name} aria-expanded={open.has(c.id)} onClick={() => toggle(c.id)}>
                            Details
                          </Button>
                          {admin && (
                            <>
                              <Button size="sm" variant="ghost" aria-label={'Edit ' + c.name} onClick={() => setEdit(c)}>Edit</Button>
                              <Button size="sm" variant="ghost" aria-label={'Delete ' + c.name} onClick={() => setDoomed(c)}>Delete</Button>
                            </>
                          )}
                        </span>
                      </td>
                    </tr>
                    {open.has(c.id) && (
                      <tr className="border-t border-border-subtle bg-elevated/30 max-md:block">
                        <td colSpan={6} className="space-y-5 px-6 py-4 max-md:block">
                          <Detail tenant={tenant} check={c} placeName={placeName} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      {edit && (
        <CheckForm
          tenant={tenant}
          check={edit === 'new' ? undefined : edit}
          places={places.data}
          devices={fleet.data}
          close={() => setEdit(undefined)}
        />
      )}
      {doomed && <Remove tenant={tenant} check={doomed} close={() => setDoomed(undefined)} />}
    </>
  )
}

function Detail({ tenant, check, placeName }: { tenant: string; check: Check; placeName: (id: string | null) => string }) {
  const results = useQuery({
    queryKey: ['check-results', tenant, check.id],
    queryFn: () => checksApi.results(tenant, check.id),
    refetchInterval: 30000,
  })
  const cell = 'px-3 py-1.5'
  return (
    <>
      {check.verdict ? (
        <table aria-label={check.name + ' by place'} className="w-full text-sm">
          <thead>
            <tr>
              {['Place', 'State', 'Time', 'Latency'].map((name) => (
                <th key={name} scope="col" className={head}>{name}</th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {check.verdict.places.map((p) => (
              <tr key={p.id ?? 'server'} className="border-t border-border-subtle">
                <th scope="row" className={cell + ' text-left font-medium'}>{p.name}</th>
                <td className={cell}>{placeText(p)}</td>
                <td className={cell}>{p.at ? formatDateTime(p.at) : '—'}</td>
                <td className={cell}>{ms(p.latency_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="text-sm">This check is off. Nothing runs it.</p>
      )}
      {results.isError ? (
        <p role="alert" className="flex flex-wrap items-center gap-3 text-sm">
          Results could not be read.
          <Button size="sm" variant="secondary" onClick={() => void results.refetch()}>Retry</Button>
        </p>
      ) : results.isLoading ? (
        <p role="status" className="text-sm">Loading results…</p>
      ) : !results.data?.length ? (
        <p className="text-sm text-text-secondary">No results stored in the last 30 days.</p>
      ) : (
        <div className="max-h-80 overflow-auto">
          <table aria-label={'Recent results for ' + check.name} className="w-full text-sm">
            <thead>
              <tr>
                {['Time', 'Place', 'Result', 'Latency', 'Loss', 'Detail'].map((name) => (
                  <th key={name} scope="col" className={head}>{name}</th>
                ))}
              </tr>
            </thead>
            <tbody className="tabular-nums">
              {results.data.map((r, n) => (
                <tr key={n} className="border-t border-border-subtle align-top">
                  <td className={cell + ' whitespace-nowrap'}>{formatDateTime(r.at)}</td>
                  <td className={cell}>{placeName(r.vantage_id)}</td>
                  <td className={cell}>{RESULT[r.state] ?? r.state}</td>
                  <td className={cell}>{ms(r.latency_ms)}</td>
                  <td className={cell}>{r.loss_pct == null ? '—' : r.loss_pct + '%'}</td>
                  {/* Written by whatever answered the check. Shown as text and cut short. */}
                  <td className={cell + ' font-mono [overflow-wrap:anywhere]'}>
                    {Object.entries(r.detail ?? {})
                      .map(([k, v]) => k + ': ' + (typeof v === 'string' ? v : JSON.stringify(v)))
                      .join('; ')
                      .slice(0, 300) || '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

function CheckForm({
  tenant,
  check,
  places,
  devices,
  close,
}: {
  tenant: string
  check?: Check
  places?: Place[]
  devices?: Device[]
  close: () => void
}) {
  const client = useQueryClient()
  const known = places ?? []
  const can = (p: Place, kind: Kind) => !!p.kinds?.includes(kind)
  // Kinds that at least one of these places lists, in the usual order.
  const offered = (ids: (string | null)[]) => {
    const from = known.filter((p) => (ids.length ? ids.includes(p.id) : true))
    return KINDS.filter((k) => from.some((p) => can(p, k)))
  }
  const [chosen, setChosen] = useState<(string | null)[]>(() => {
    const before = check ? [...(check.from_server ? [null] : []), ...check.agents] : [null]
    return before.filter((id) => known.some((p) => p.id === id && (!check || can(p, check.kind))))
  })
  const [kind, setKind] = useState<Kind>(() => check?.kind ?? offered(chosen)[0] ?? 'ping')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const removed = check?.agents.some((id) => !known.some((p) => p.id === id))
  const kinds = offered(chosen)
  // Values of the check being edited fill the fields of its own kind only.
  const old = check?.kind === kind ? check : undefined
  const title = check ? 'Edit check' : 'Add check'
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && close()}>
      <DialogContent className="max-h-[90dvh] max-w-xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            TOD runs the check from each chosen place and compares what they report.
          </DialogDescription>
        </DialogHeader>
        {!places ? (
          <p role="alert">The places a check can run from could not be read. Close this and retry.</p>
        ) : (
          <form
            className="space-y-4 text-sm"
            onSubmit={async (e) => {
              e.preventDefault()
              const data = new FormData(e.currentTarget)
              const text = (name: string) => String(data.get(name) ?? '').trim()
              const number = (name: string) => (text(name) ? Number(text(name)) : null)
              const options: CheckBody['options'] =
                kind === 'dns'
                  ? { server: text('server'), record: text('record') }
                  : kind === 'http'
                    ? {
                        method: text('method'),
                        ...(number('status') != null && { status: number('status')! }),
                        ...(text('match') && { match: text('match') }),
                      }
                    : kind === 'certificate'
                      ? { warn_days: number('warn_days') ?? 14 }
                      : {}
              const body: CheckBody = {
                name: text('name'),
                kind,
                target: text('target'),
                port: kind === 'tcp' || kind === 'certificate' ? number('port') : null,
                options,
                interval_s: number('interval_s') ?? 60,
                timeout_s: number('timeout_s') ?? 5,
                from_server: chosen.includes(null),
                agents: chosen.filter((id): id is string => id !== null),
                failing_after: number('failing_after') ?? 2,
                min_vantages: number('min_vantages') ?? 1,
                device_id: text('device_id') || null,
                enabled: data.get('enabled') === 'on',
              }
              setBusy(true)
              setError('')
              try {
                await checksApi.save(tenant, body, check?.id)
                void client.invalidateQueries({ queryKey: ['checks', tenant] })
                close()
              } catch (err) {
                setError(refusal(err))
              } finally {
                setBusy(false)
              }
            }}
          >
            <label className="block">
              Name
              <Input className="mt-2" name="name" required maxLength={100} defaultValue={check?.name} />
            </label>
            <label className="block">
              Kind
              <NativeSelect
                className="mt-2 w-full"
                value={kind}
                onChange={(e) => {
                  const next = e.target.value as Kind
                  setKind(next)
                  // A place that cannot run the new kind is no longer chosen.
                  setChosen(chosen.filter((id) => known.some((p) => p.id === id && can(p, next))))
                }}
              >
                {[...new Set([...kinds, kind])].sort((a, b) => KINDS.indexOf(a) - KINDS.indexOf(b)).map((k) => (
                  <option key={k} value={k}>{KIND[k]}</option>
                ))}
              </NativeSelect>
            </label>
            <div key={kind} className="space-y-4">
              <label className="block">
                {kind === 'http' ? 'URL' : kind === 'dns' ? 'Name to look up' : 'Address or DNS name'}
                <Input className="mt-2 font-mono" name="target" required maxLength={2048} autoComplete="off" defaultValue={old?.target} />
              </label>
              {(kind === 'tcp' || kind === 'certificate') && (
                <label className="block">
                  {kind === 'tcp' ? 'Port' : 'Port (443 if left empty)'}
                  <Input className="mt-2" name="port" type="number" min={1} max={65535} required={kind === 'tcp'} defaultValue={old?.port ?? ''} />
                </label>
              )}
              {kind === 'certificate' && (
                <label className="block">
                  Warn this many days before it expires
                  <Input className="mt-2" name="warn_days" type="number" min={1} max={90} required defaultValue={old?.options.warn_days ?? 14} />
                </label>
              )}
              {kind === 'dns' && (
                <>
                  <label className="block">
                    DNS server address
                    <Input className="mt-2 font-mono" name="server" required maxLength={45} autoComplete="off" defaultValue={old?.options.server} />
                  </label>
                  <label className="block">
                    Record type
                    <NativeSelect className="mt-2 w-full" name="record" defaultValue={old?.options.record ?? 'A'}>
                      {RECORDS.map((r) => <option key={r}>{r}</option>)}
                    </NativeSelect>
                  </label>
                </>
              )}
              {kind === 'http' && (
                <>
                  <label className="block">
                    Method
                    <NativeSelect className="mt-2 w-full" name="method" defaultValue={old?.options.method ?? 'GET'}>
                      <option>GET</option>
                      <option>HEAD</option>
                    </NativeSelect>
                  </label>
                  <label className="block">
                    Expected status (optional)
                    <Input className="mt-2" name="status" type="number" min={100} max={599} defaultValue={old?.options.status ?? ''} />
                  </label>
                  <label className="block">
                    Text the answer must contain (optional)
                    <Input className="mt-2" name="match" maxLength={200} defaultValue={old?.options.match ?? ''} />
                  </label>
                </>
              )}
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block">
                Run every (seconds)
                <Input className="mt-2" name="interval_s" type="number" min={30} max={3600} required defaultValue={check?.interval_s ?? 60} />
              </label>
              <label className="block">
                Give up after (seconds)
                <Input className="mt-2" name="timeout_s" type="number" min={1} max={10} required defaultValue={check?.timeout_s ?? 5} />
              </label>
            </div>
            <fieldset className="space-y-1">
              <legend>Run from</legend>
              {known.map((p) => {
                const why = !p.kinds ? 'Not reported yet; update the remote poller (the TOD agent program)' : can(p, kind) ? '' : 'Cannot run ' + KIND[kind].toLowerCase() + ' checks'
                const id = 'check-place-' + (p.id ?? 'server')
                return (
                  <div key={id} className="flex flex-wrap items-center gap-2">
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        disabled={!!why}
                        aria-describedby={why ? id : undefined}
                        checked={!why && chosen.includes(p.id)}
                        onChange={(e) => setChosen(e.target.checked ? [...chosen, p.id] : chosen.filter((c) => c !== p.id))}
                      />
                      {p.name}
                    </label>
                    {why && <span id={id} className="text-text-secondary">{why}</span>}
                  </div>
                )
              })}
              {removed && <p className="text-text-secondary">A remote poller this check ran from was removed. Saving leaves it out.</p>}
            </fieldset>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block">
                Failures in a row before a place counts as failing
                <Input className="mt-2" name="failing_after" type="number" min={1} max={10} required defaultValue={check?.failing_after ?? 2} />
              </label>
              <label className="block">
                Places that must be failing before the check is failing
                <Input className="mt-2" name="min_vantages" type="number" min={1} max={Math.max(1, chosen.length)} required defaultValue={check?.min_vantages ?? 1} />
              </label>
            </div>
            <div>
            <label htmlFor="check-device">Device (optional)</label>
            <DevicePicker id="check-device" className="mt-2" name="device_id" aria-describedby="check-device-note" defaultValue={check?.device_id ?? ''} devices={devices} />
            <p id="check-device-note" className="mt-1 text-text-secondary">
              A check with no device shows its state here but raises no alert.
            </p>
            </div>
            <label className="flex items-center gap-2">
              <input type="checkbox" name="enabled" defaultChecked={check?.enabled ?? true} />
              Enabled
            </label>
            <p className="text-text-secondary">An organization can have 200 checks. One remote poller can run 100.</p>
            {error && <p role="alert" className="text-error">{error}</p>}
            <Button disabled={busy}>{busy ? 'Saving…' : check ? 'Save' : title}</Button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}

function Remove({ tenant, check, close }: { tenant: string; check: Check; close: () => void }) {
  const client = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && close()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete check</DialogTitle>
          <DialogDescription>
            This deletes {check.name} and its stored results. It cannot be undone.
          </DialogDescription>
        </DialogHeader>
        {error && <p role="alert" className="pb-4 text-sm">{error}</p>}
        <div className="flex gap-2">
        <Button variant="secondary" autoFocus disabled={busy} onClick={close}>
          Cancel
        </Button>
        <Button
          variant="destructive"
          disabled={busy}
          onClick={async () => {
            setBusy(true)
            setError('')
            try {
              await checksApi.remove(tenant, check.id)
              void client.invalidateQueries({ queryKey: ['checks', tenant] })
              close()
            } catch (err) {
              const message = refusal(err)
              setError(message === NO_ANSWER ? 'TOD did not answer. The check may not have been deleted. Try again.' : message)
              setBusy(false)
            }
          }}
        >
          {busy ? 'Deleting…' : 'Delete check'}
        </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
