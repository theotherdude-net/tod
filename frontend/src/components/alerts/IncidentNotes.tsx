import { formatDateTime } from '@/lib/utils'
import { confirmAction } from '@/components/ui/confirm-action'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import type { AlertEvent } from '@/lib/alertsApi'
import { isOperator, useAuth } from '@/lib/auth'
import { Button } from '@/components/ui/button'

type Note = {
  id: string
  created_at: string
  body: string
  resolution: boolean
  share_evidence: boolean
  removable: boolean
}

type Noted = Pick<AlertEvent, 'id' | 'tenant_id' | 'device_id' | 'resolved_at'>

export function IncidentNotes({ alert }: { alert: Noted }) {
  const [open, toggle] = useState(false)
  if (!alert.device_id) return null
  return (
    <details className="text-xs my-1" onToggle={(e) => toggle(e.currentTarget.open)}>
      <summary className="cursor-pointer text-text-secondary">Incident notes</summary>
      {open && <Notes key={alert.id} alert={alert} />}
    </details>
  )
}

function Notes({ alert }: { alert: Noted }) {
  const { user } = useAuth()
  const url = '/api/tenants/' + alert.tenant_id + '/alerts/' + alert.id + '/notes'
  const query = useQuery({
    queryKey: ['notes', url, user?.id],
    queryFn: async () => (await api.get<{ items: Note[]; more: boolean }>(url)).data,
    staleTime: 0,
    gcTime: 0,
  })
  const [body, edit] = useState('')
  const [resolution, verify] = useState(false)
  const [shared, share] = useState(false)
  const [busy, working] = useState(false)
  const [error, report] = useState('')
  async function save(id?: string) {
    working(true)
    report('')
    try {
      if (id) await api.delete(url + '/' + id)
      else {
        await api.post(url, { body: body.trim(), resolution, share_evidence: shared })
        edit('')
        verify(false)
        share(false)
      }
      await query.refetch()
    } catch {
      report('Could not save the change. Check access, alert state and note content.')
    } finally {
      working(false)
    }
  }
  return (
    <div className="space-y-2 p-3 border border-border rounded bg-panel">
      {query.isPending
        ? 'Loading notes…'
        : query.isError
          ? 'Notes unavailable'
          : !query.data.items.length
            ? 'No team notes yet.'
            : query.data.items.map((note) => (
                <div key={note.id} className="break-words">
                  <small>
                    {formatDateTime(note.created_at)} ·{' '}
                    {note.resolution ? 'Operator-verified resolution' : 'Note'} ·{' '}
                    {note.share_evidence ? 'Shared with evidence readers' : 'Team only'}
                  </small>
                  <p>{note.body}</p>
                  {isOperator(user) && note.removable && (
                    <button
                      className="text-error"
                      disabled={busy}
                      onClick={async () => {
                        if (await confirmAction('Delete this note?')) void save(note.id)
                      }}
                    >
                      Delete note
                    </button>
                  )}
                </div>
              ))}
      {query.data?.more && <p>Showing the 50 most recent notes.</p>}
      {isOperator(user) && (
        <fieldset disabled={busy} className="space-y-2">
          <input
            aria-label="Team note"
            className="w-full rounded p-2 border border-border bg-elevated"
            value={body}
            maxLength={500}
            onChange={(e) => edit(e.target.value)}
            placeholder="One line for your team. Leave out secrets and raw configuration."
          />
          {alert.resolved_at && (
            <label className="block">
              <input
                type="checkbox"
                checked={resolution}
                onChange={(e) => verify(e.target.checked)}
              />{' '}
              I verified this resolution
            </label>
          )}
          <label className="block">
            <input type="checkbox" checked={shared} onChange={(e) => share(e.target.checked)} />{' '}
            Include in API evidence and local model searches for this organization
          </label>
          <Button type="button" size="sm" disabled={!body.trim() || busy} onClick={() => save()}>
            Save team note
          </Button>
          {error && <p role="alert">{error}</p>}
        </fieldset>
      )}
    </div>
  )
}
