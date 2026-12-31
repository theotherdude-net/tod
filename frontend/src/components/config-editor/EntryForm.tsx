/**
 * EntryForm -- dialog for adding or editing a RouterOS entry.
 * Dynamically generates form fields based on the entry properties
 * with type heuristics for boolean, IP, and numeric fields.
 */

import { getErrorMessage } from '@/lib/errors'
import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

/** Fields that are read-only and should be skipped in edit mode */
const SKIP_FIELDS = new Set(['.id', 'running', 'dynamic', 'default', 'invalid'])

/** Fields that should render as checkboxes */
const BOOLEAN_FIELDS = new Set([
  'disabled',
  'running',
  'active',
  'dynamic',
  'default',
  'invalid',
  'passthrough',
  'logging',
])

function isBooleanValue(value: string): boolean {
  return ['true', 'false', 'yes', 'no'].includes(value.toLowerCase())
}

function isIpLike(value: string): boolean {
  return /^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}(\/\d{1,2})?$/.test(value)
}

function isNumeric(value: string): boolean {
  return /^\d+$/.test(value)
}

interface EntryFormProps {
  target?: string
  open: boolean
  onClose: () => void
  mode: 'add' | 'edit'
  entry?: Record<string, string>
  /** All columns from the table (used for add mode field generation) */
  columns: string[]
  onSubmit: (properties: Record<string, string>) => Promise<void>
}

export function EntryForm({ target, open, onClose, mode, entry, columns, onSubmit }: EntryFormProps) {
  const editableFields =
    mode === 'edit' && entry
      ? Object.keys(entry).filter((k) => !SKIP_FIELDS.has(k))
      : columns.filter((k) => !SKIP_FIELDS.has(k))

  const [values, setValues] = useState<Record<string, string>>(() => {
    if (mode === 'edit' && entry) {
      const v: Record<string, string> = {}
      for (const key of editableFields) {
        v[key] = entry[key] ?? ''
      }
      return v
    }
    // Add mode: empty values for each column
    const v: Record<string, string> = {}
    for (const key of editableFields) {
      v[key] = ''
    }
    return v
  })

  // RouterOS lists only the properties in use, and an empty list names none.
  const [added, setAdded] = useState<string[]>([])
  const [another, setAnother] = useState('')
  const addProperty = () => {
    const name = another.trim()
    if (name && !(name in values)) {
      setAdded([...added, name])
      setValues({ ...values, [name]: '' })
    }
    setAnother('')
  }

  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const changes = Object.entries(values).filter(([key, value]) =>
    mode === 'add' ? value !== '' : value !== (entry?.[key] ?? ''),
  )

  const handleSubmit = async () => {
    setSubmitting(true)
    setError(null)
    try {
      await onSubmit(Object.fromEntries(changes))
      onClose()
    } catch (err) {
      setError(getErrorMessage(err, 'The router did not make the change.'))
    } finally {
      setSubmitting(false)
    }
  }

  const renderField = (key: string) => {
    const value = values[key] ?? ''
    const originalValue = entry?.[key] ?? ''

    // Determine field type via heuristics
    if (key !== 'comment' && (BOOLEAN_FIELDS.has(key) || isBooleanValue(originalValue))) {
      const checked = value === 'true' || value === 'yes'
      return (
        <div key={key} className="flex items-center gap-2">
          <Checkbox
            id={key}
            checked={checked}
            onCheckedChange={(c) =>
              setValues((prev) => ({ ...prev, [key]: c ? 'true' : 'false' }))
            }
          />
          <Label htmlFor={key} className="text-xs text-text-secondary">
            {key}
          </Label>
        </div>
      )
    }

    return (
      <div key={key} className="space-y-1">
        <Label htmlFor={key} className="text-xs text-text-secondary">
          {key}
        </Label>
        <Input
          id={key}
          value={value}
          onChange={(e) => setValues((prev) => ({ ...prev, [key]: e.target.value }))}
          placeholder={
            isIpLike(originalValue) ? '0.0.0.0/0' : isNumeric(originalValue) ? '0' : ''
          }
          type={isNumeric(originalValue) && !isIpLike(originalValue) ? 'number' : 'text'}
          className="h-9 text-sm bg-elevated/50 border-border font-mono"
        />
      </div>
    )
  }

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg max-h-[80vh] overflow-y-auto bg-panel border-border text-text-primary">
        <DialogHeader>
          <DialogTitle>
            {mode === 'add' ? 'Add an entry' : 'Edit entry'}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-3 py-2">
          {[...editableFields, ...added].map(renderField)}
          <div className="space-y-1">
            <Label htmlFor="another-property">Another property</Label>
            <div className="flex gap-2">
              <Input id="another-property" value={another} placeholder="comment" onChange={(e) => setAnother(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addProperty() } }} />
              <Button size="sm" variant="secondary" onClick={addProperty} disabled={!another.trim()}>Include</Button>
            </div>
          </div>
        </div>

        {!!changes.length && <div className="text-xs space-y-1 break-all">
          <strong>Proposed changes · {target}</strong>
          {changes.map(([key, value]) => <p key={key}>{key} · {
            /key|secret|password|token|community|script|source|passphrase/i.test(key)
              ? 'value hidden'
              : (entry?.[key] ?? 'absent') + ' → ' + (value || '(empty)')
          }</p>)}
          <p>Direct edits apply immediately and can interrupt access. No automatic rollback.</p>
        </div>}

        {error && (
          <p role="alert" className="text-sm text-error">{error}</p>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="outline" size="sm" onClick={onClose} className="text-xs">
            Cancel
          </Button>
          <Button size="sm" onClick={handleSubmit} disabled={submitting || !changes.length} className="text-xs gap-1">
            {submitting && <Loader2 className="h-3 w-3 animate-spin" />}
            {mode === 'add' ? 'Add' : 'Save'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
