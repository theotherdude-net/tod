import { useState } from 'react'
import { DudeFilePicker } from '@/components/network/DudeFilePicker'
import type { DeviceFile } from '@/lib/dudeFormat'
import { devicesApi } from '@/lib/api'
import { getLicenseStatus, type LicenseStatus } from '@/lib/settingsApi'
import { licenseProjection, parsePreview, inventoryConflicts, type Candidate } from './dude'

export function DudeReview({
  tenant,
  onSelect,
  disabled,
}: {
  tenant: string
  onSelect: (rows: Candidate[] | null) => void
  disabled: boolean
}) {
  const [rows, setRows] = useState<Candidate[]>([])
  const [blocked, setBlocked] = useState(new Set<string>())
  const [selected, setSelected] = useState(new Set<string>())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [license, setLicense] = useState<LicenseStatus | null>(null)
  const projection = licenseProjection(license, selected.size)
  async function load(file: File | DeviceFile) {
    setBusy(true)
    setError('')
    onSelect([])
    try {
      if ('size' in file && file.size > 1024 * 1024) throw new Error()
      const batch = parsePreview(
        'format' in file ? JSON.stringify(file) : await file.text(),
        tenant,
      )
      const existing: Candidate[] = []
      for (let page = 1; ; page++) {
        const result = await devicesApi.list(tenant, { page, page_size: 100, sort_by: 'hostname' })
        existing.push(...result.items)
        if (existing.length >= result.total) break
        if (!result.items.length) throw new Error()
      }
      setLicense(await getLicenseStatus().catch(() => null))
      setBlocked(inventoryConflicts(batch, existing))
      setRows(batch)
    } catch {
      setError(
        'Could not verify this preview. Check the organization, file format and inventory access.',
      )
      onSelect(null)
    } finally {
      setBusy(false)
    }
  }
  const names = new Map(rows.map((d) => [d.ip_address, d.hostname]))
  function choose(next: Set<string>) {
    setSelected(next)
    // Upstream hints are for review only. Never forward unapproved relationships.
    onSelect(
      rows
        .filter((d) => next.has(d.ip_address))
        .map(({ hostname, ip_address }) => ({ hostname, ip_address })),
    )
  }
  return (
    <fieldset
      disabled={disabled || busy}
      className="col-span-2 rounded-md border border-border p-3 space-y-2 text-xs"
    >
      <legend>The Dude import</legend>
      {rows.length === 0 ? (
        <>
          <p className="text-text-secondary">
            Open a Dude export to review device names and addresses. The original file stays on this
            device.
          </p>
          <DudeFilePicker
            key={tenant}
            tenant={tenant}
            mode="devices"
            disabled={disabled || busy}
            onReady={load}
            onJSON={load}
          />
        </>
      ) : (
        <>
          <p>
            {selected.size} selected · {blocked.size} existing names or addresses excluded
          </p>
          <p
            aria-live="polite"
            className={projection.warning ? 'text-warning' : 'text-text-secondary'}
          >
            {projection.text}
          </p>
          <p>
            Managing customer networks requires an MSP license at any device count. Hosted resale
            and ISP subscriber access are prohibited. An active MSP license allows up to two named
            IT staff per customer, restricted to their own organization.
          </p>
          <p>
            Verify every target before adding. TOD will use the chosen device credential to contact
            devices. Some devices may succeed even if others fail.
          </p>
          <div className="flex gap-4 text-accent">
            <button
              type="button"
              onClick={() =>
                choose(new Set(rows.map((d) => d.ip_address).filter((ip) => !blocked.has(ip))))
              }
            >
              Select eligible
            </button>
            <button type="button" onClick={() => choose(new Set())}>
              Clear selection
            </button>
            <button
              type="button"
              onClick={() => {
                setRows([])
                setSelected(new Set())
                onSelect(null)
              }}
            >
              Remove preview
            </button>
          </div>
          {rows.some((d) => d.upstream_ip) && (
            <p>
              Upstream hints are for review only. Set confirmed dependencies in Fleet Health after
              adding devices.
            </p>
          )}
          <div className="max-h-48 overflow-auto">
            {rows.map((row) => (
              <label key={row.ip_address} className="flex items-center gap-2 p-1">
                <input
                  type="checkbox"
                  disabled={blocked.has(row.ip_address)}
                  checked={selected.has(row.ip_address)}
                  onChange={(e) => {
                    const next = new Set(selected)
                    if (e.target.checked) next.add(row.ip_address)
                    else next.delete(row.ip_address)
                    choose(next)
                  }}
                />
                <span className="font-mono">{row.ip_address}</span>
                <span className="break-all">{row.hostname}</span>
                {row.upstream_ip && (
                  <span className="break-all text-text-secondary">
                    Upstream · {names.get(row.upstream_ip) ?? row.upstream_ip}
                    {!selected.has(row.upstream_ip) && ' (outside selection)'}
                  </span>
                )}
                {blocked.has(row.ip_address) && ' · Conflict'}
              </label>
            ))}
          </div>
        </>
      )}
      {busy && <p role="status">Checking inventory…</p>}
      {error && <p role="alert">{error}</p>}
    </fieldset>
  )
}
