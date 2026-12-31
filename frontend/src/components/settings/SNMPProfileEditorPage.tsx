import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { snmpProfilesApi, type SNMPProfileResponse } from '@/lib/api'
import { canWrite, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { counted } from '@/lib/utils'
import { SNMPTemplateEditor } from './SNMPTemplateEditor'
import { CATEGORIES } from './snmpTemplate'

type Opening = { id: string; copy: boolean; devices: number } | 'new' | null

export function SNMPProfileEditorPage({ tenantId }: { tenantId: string }) {
  const client = useQueryClient()
  const [opening, setOpening] = useState<Opening>(null)
  // The list leaves out what each one collects, so it is read when one is opened.
  const id = opening && opening !== 'new' ? opening.id : ''
  const one = useQuery({
    queryKey: ['snmp-profile', tenantId, id],
    queryFn: () => snmpProfilesApi.get(tenantId, id),
    enabled: !!id,
    // An editor starts from what is saved now, and nothing replaces it while someone types.
    gcTime: 0,
    staleTime: Infinity,
    retry: false,
  })
  const close = () => {
    void client.invalidateQueries({ queryKey: ['snmp-profiles', tenantId] })
    setOpening(null)
  }
  if (opening === 'new') return <SNMPTemplateEditor tenantId={tenantId} onClose={close} />
  if (opening && one.data) return <SNMPTemplateEditor tenantId={tenantId} from={one.data} copy={opening.copy} devices={opening.devices} onClose={close} />
  return (
    <>
      <PageHeader>SNMP collection templates</PageHeader>
      <p className="mt-2 text-text-secondary">What TOD collects from each kind of SNMP device.</p>
      {opening && (one.isError ? (
        <p role="alert" className="mt-5 text-sm">
          {getErrorMessage(one.error, 'It did not open.')}{' '}
          <Button size="sm" variant="secondary" onClick={() => void one.refetch()}>Try again</Button>
        </p>
      ) : <p role="status" className="mt-5 text-sm text-text-secondary">Opening…</p>)}
      <List tenantId={tenantId} onOpen={setOpening} />
    </>
  )
}

function List({ tenantId, onOpen }: { tenantId: string; onOpen: (opening: Opening) => void }) {
  const { user } = useAuth()
  const client = useQueryClient()
  const writable = canWrite(user)
  const all = useQuery({ queryKey: ['snmp-profiles', tenantId], queryFn: () => snmpProfilesApi.list(tenantId), retry: false })
  const remove = useMutation({
    mutationFn: (id: string) => snmpProfilesApi.delete(tenantId, id),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['snmp-profiles', tenantId] })
      toast({ title: 'SNMP collection template deleted' })
    },
  })
  const rows = (items: SNMPProfileResponse[]) => (
    <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
      {items.map(p => (
        <li key={p.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-6 py-3">
          <div className="min-w-0 flex-1 basis-64 [overflow-wrap:anywhere]">
            <p className="font-medium">{p.name}</p>
            <p className="text-text-secondary">{p.description || CATEGORIES[p.category ?? 'generic']}</p>
          </div>
          {p.device_count > 0 && <span className="text-text-secondary">{counted(p.device_count, 'device uses', 'devices use')} it</span>}
          {writable && (
            <span className="flex gap-1">
              {!p.is_system && <Button size="sm" variant="ghost" aria-label={'Edit ' + p.name} onClick={() => onOpen({ id: p.id, copy: false, devices: p.device_count })}>Edit</Button>}
              <Button size="sm" variant="ghost" aria-label={'Copy ' + p.name} onClick={() => onOpen({ id: p.id, copy: true, devices: p.device_count })}>Copy</Button>
              {!p.is_system && (
                <Button size="sm" variant="ghost" aria-label={'Delete ' + p.name} disabled={remove.isPending || p.device_count > 0}
                  title={p.device_count > 0 ? 'Give its devices another SNMP collection template first' : undefined}
                  onClick={async () => {
                    if (await confirmAction('Delete this SNMP collection template? This can’t be undone.', p.name)) remove.mutate(p.id)
                  }}>Delete</Button>
              )}
            </span>
          )}
        </li>
      ))}
    </ul>
  )
  const own = all.data?.filter(p => !p.is_system) ?? []
  return (
    <>
      {writable && <Button className="mt-5" onClick={() => onOpen('new')}>New SNMP collection template</Button>}
      <div className="mt-6 text-sm">
        {remove.isError && <p role="alert" className="mb-3 text-error">{getErrorMessage(remove.error, 'It was not deleted.')}</p>}
        {all.isError && (
          <p role="alert" className="mb-3">
            {getErrorMessage(all.error, 'The SNMP collection templates did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void all.refetch()}>Try again</Button>
          </p>
        )}
        {all.isPending ? <p role="status" className="text-text-secondary">Loading…</p> : all.data && (
          <>
            <section aria-labelledby="own">
              <h2 id="own" className="mb-3 text-base font-semibold">Yours</h2>
              {own.length ? rows(own) : <p className="text-text-secondary">None yet. Copy a built-in one, or start a new one.</p>}
            </section>
            <section aria-labelledby="built-in" className="mt-8">
              <h2 id="built-in" className="mb-3 text-base font-semibold">Built in</h2>
              {rows(all.data.filter(p => p.is_system))}
            </section>
          </>
        )}
      </div>
    </>
  )
}
