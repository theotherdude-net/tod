import { useEffect, useId, useMemo, useRef, useState, type InputHTMLAttributes } from 'react'
import { Input } from './input'

export type PickableDevice = { id: string; hostname: string; ip_address?: string | null }
const SHOWN = 8

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'defaultValue' | 'onChange' | 'name'> & {
  devices: PickableDevice[] | undefined
  /** The form field that carries the chosen device's ID. */
  name?: string
  defaultValue?: string
  onPick?: (id: string) => void
  /** Devices at this address come first. It is a hint: the person still chooses. */
  address?: string
}

/** Choose one device by typing part of its name or address. For lists too long to read. */
export function DevicePicker({ devices, name, defaultValue = '', onPick, address, className, ...input }: Props) {
  const list = useId()
  const box = useRef<HTMLInputElement>(null)
  const [id, setId] = useState(defaultValue)
  /** What is being typed, or null while the box shows the chosen device. */
  const [typed, setTyped] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [at, setAt] = useState(-1)
  const chosen = devices?.find((d) => d.id === id)
  const found = useMemo(() => {
    const wanted = (typed ?? '').trim().toLowerCase()
    const near = (d: PickableDevice) => (address && d.ip_address === address ? 0 : 1)
    return (devices ?? [])
      .filter((d) => d.hostname.toLowerCase().includes(wanted) || d.ip_address?.includes(wanted))
      .sort((a, b) => near(a) - near(b) || a.hostname.localeCompare(b.hostname) || a.id.localeCompare(b.id))
  }, [devices, typed, address])
  const shown = found.slice(0, SHOWN)
  const loose = !!typed?.trim()
  useEffect(() => {
    box.current?.setCustomValidity(loose ? 'Choose a device from the list.' : '')
  }, [loose])

  const pick = (next: string) => {
    setId(next)
    setTyped(null)
    setOpen(false)
    setAt(-1)
    onPick?.(next)
  }
  return (
    <div className={className}>
      <Input
        {...input}
        ref={box}
        role="combobox"
        autoComplete="off"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={list}
        aria-activedescendant={open && shown[at] ? `${list}-${at}` : undefined}
        placeholder={input.placeholder ?? 'Type a name or address'}
        value={typed ?? chosen?.hostname ?? ''}
        onChange={(e) => {
          setTyped(e.target.value)
          setOpen(true)
          setAt(e.target.value.trim() ? 0 : -1)
          if (id) {
            setId('')
            onPick?.('')
          }
        }}
        onClick={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault()
            if (!open) setOpen(true)
            else setAt((n) => Math.max(0, Math.min(shown.length - 1, n + (e.key === 'ArrowDown' ? 1 : -1))))
          } else if (e.key === 'Enter' && open) {
            e.preventDefault()
            if (shown[at]) pick(shown[at].id)
          } else if (e.key === 'Escape' && open) {
            // The list closes. The dialog around it stays.
            e.preventDefault()
            e.stopPropagation()
            e.nativeEvent.stopImmediatePropagation()
            setOpen(false)
          }
        }}
      />
      {name && <input type="hidden" name={name} value={id} />}
      {open && devices && (
        // The press must not take the focus from the box, or the list closes before the click.
        <div className="mt-1 overflow-hidden rounded-lg border border-border bg-panel" onMouseDown={(e) => e.preventDefault()}>
          <ul id={list} role="listbox" aria-label="Devices">
            {shown.map((d, n) => (
              <li
                key={d.id}
                id={`${list}-${n}`}
                role="option"
                aria-selected={n === at}
                className="flex cursor-pointer flex-wrap justify-between gap-x-4 px-3 py-1.5 text-sm hover:bg-accent-soft aria-selected:bg-accent-soft"
                onClick={() => pick(d.id)}
              >
                <span className="[overflow-wrap:anywhere]">{d.hostname}</span>
                <span className="tabular-nums text-text-muted">
                  {d.ip_address}
                  {address && d.ip_address === address && ' · same address'}
                </span>
              </li>
            ))}
          </ul>
          {(found.length > SHOWN || !found.length) && (
            <p role="status" className="px-3 py-1.5 text-xs text-text-muted">
              {found.length ? `${found.length - SHOWN} more. Type part of a name or address.` : 'No device matches.'}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
