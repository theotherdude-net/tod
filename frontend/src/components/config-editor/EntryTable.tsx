import { useState } from 'react'
import { ChevronRight, Pencil, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn, counted } from '@/lib/utils'
import { canWrite, useAuth } from '@/lib/auth'

interface EntryTableProps {
  entries: Record<string, string>[]
  currentPath: string
  isLoading: boolean
  error: string | null
  onEdit: (entry: Record<string, string>) => void
  onDelete: (entry: Record<string, string>) => void
  onAdd: () => void
  onRetry: () => void
}


const identifiers = ['name', 'default-name', 'address', 'interface', 'chain', 'action', 'dst-address', 'gateway', 'comment']

function Entry({ entry, index, single, writable, onEdit, onDelete }: Pick<EntryTableProps, 'onEdit' | 'onDelete'> & {
  entry: Record<string, string>
  index: number
  single: boolean
  writable: boolean
}) {
  const [expanded, setExpanded] = useState(false)
  const open = single || expanded
  const title = [...new Set(identifiers.map(key => entry[key]).filter(Boolean))].slice(0, 3).join(' · ') || `Entry ${index + 1}`
  return (
    <li className="min-w-0 [overflow-wrap:anywhere]">
      <div className="flex items-center gap-1 py-1.5">
        {single ? <strong className="min-w-0 flex-1 py-1">{title}</strong> : (
          <button type="button" aria-expanded={open} onClick={() => setExpanded(!open)}
            className="flex min-w-0 flex-1 items-center gap-2 py-1 text-left font-medium hover:text-accent">
            <ChevronRight aria-hidden className={cn('size-4 shrink-0', open && 'rotate-90')} />
            <span>{title}</span>
          </button>
        )}
        {entry.disabled === 'true' && <span className="text-text-muted">Disabled</span>}
        {writable && (
          <>
            <button type="button" title="Edit" aria-label={`Edit ${title}`} onClick={() => onEdit(entry)}
              className="rounded-full p-2 text-text-muted hover:bg-elevated hover:text-text-primary">
              <Pencil className="size-3.5" />
            </button>
            <button type="button" title="Delete" aria-label={`Delete ${title}`} onClick={() => onDelete(entry)}
              className="rounded-full p-2 text-text-muted hover:bg-error/20 hover:text-error">
              <Trash2 className="size-3.5" />
            </button>
          </>
        )}
      </div>
      {open && (
        <dl className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,14rem),1fr))] gap-x-6 pb-3 pl-6">
          {Object.keys(entry).filter(key => key !== '.id').sort().map(key => (
            <div key={key} className="min-w-0 py-1.5">
              <dt className="text-xs text-text-muted">{key}</dt>
              <dd className="whitespace-pre-wrap font-mono text-text-primary">{entry[key] || '—'}</dd>
            </div>
          ))}
        </dl>
      )}
    </li>
  )
}

export function EntryTable({
  entries,
  currentPath,
  isLoading,
  error,
  onEdit,
  onDelete,
  onAdd,
  onRetry,
}: EntryTableProps) {
  const { user } = useAuth()
  const writable = canWrite(user)

  if (error) {
    // A menu such as /ip only holds other menus. RouterOS has no list to give for it.
    if (/no such command/i.test(error)) {
      return <p role="status">{currentPath} has no list of its own. Open one of the menus inside it.</p>
    }
    return (
      <div role="alert">
        <p>{currentPath} could not be read. {error}</p>
        <Button size="sm" variant="secondary" className="mt-3" onClick={onRetry}>Try again</Button>
      </div>
    )
  }

  if (isLoading) return <p role="status" className="text-text-secondary">Reading {currentPath}…</p>

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 [overflow-wrap:anywhere]">
          <h2>{currentPath}</h2>
          <p className="text-sm text-text-secondary">{counted(entries.length, 'entry', 'entries')}</p>
        </div>
        {writable && <Button size="sm" variant="secondary" onClick={onAdd}>Add</Button>}
      </div>

      {entries.length > 0 && (
        <ul className="divide-y divide-border-subtle border-t border-border-subtle">
          {entries.map((entry, i) => (
            <Entry key={entry['.id'] || i} entry={entry} index={i} single={entries.length === 1}
              writable={writable} onEdit={onEdit} onDelete={onDelete} />
          ))}
        </ul>
      )}
    </div>
  )
}
