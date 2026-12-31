import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { canWrite, isSuperAdmin, useAuth } from '@/lib/auth'
import { getErrorMessage } from '@/lib/errors'
import { useUIStore } from '@/lib/store'
import { templatesApi, type TemplateCreateData, type TemplateResponse } from '@/lib/templatesApi'
import { counted, formatDate, formatDateTime } from '@/lib/utils'
import { PushProgressPanel } from './PushProgressPanel'
import { TemplateEditor } from './TemplateEditor'
import { TemplatePushWizard } from './TemplatePushWizard'

export function TemplatesPage() {
  const { user } = useAuth()
  const selected = useUIStore(s => s.selectedTenantId)
  const tenantId = isSuperAdmin(user) ? selected : user?.tenant_id
  if (!tenantId) {
    return (
      <>
        <PageHeader>Templates</PageHeader>
        <p className="mt-2 text-text-secondary">Select an organization in the header to manage templates.</p>
      </>
    )
  }
  return <OrganizationTemplates key={tenantId} tenantId={tenantId} writable={canWrite(user)} />
}

function OrganizationTemplates({ tenantId, writable }: { tenantId: string; writable: boolean }) {
  const queryClient = useQueryClient()
  const [tag, setTag] = useState('')
  const [run, setRun] = useState<string | null>(null)
  const [editing, setEditing] = useState<TemplateResponse | 'new' | null>(null)
  const [pushing, setPushing] = useState<TemplateResponse | null>(null)

  const templates = useQuery({ queryKey: ['templates', tenantId], queryFn: () => templatesApi.list(tenantId) })
  const runs = useQuery({
    queryKey: ['template-runs', tenantId],
    queryFn: () => templatesApi.recentPushes(tenantId),
    refetchInterval: q => (q.state.data?.some(r => r.remaining) ? 30000 : false),
  })
  const changed = () => {
    void queryClient.invalidateQueries({ queryKey: ['templates', tenantId] })
    setEditing(null)
  }
  const open = useMutation({
    mutationFn: ({ id }: { id: string; push?: boolean }) => templatesApi.get(tenantId, id),
    onSuccess: (template, { push }) => (push ? setPushing : setEditing)(template),
  })
  const remove = useMutation({
    mutationFn: (id: string) => templatesApi.delete(tenantId, id),
    onSuccess: () => { toast({ title: 'Template deleted' }); changed() },
    onError: err => toast({ title: 'The template was not deleted', description: getErrorMessage(err), variant: 'destructive' }),
  })
  const save = async (data: TemplateCreateData) => {
    if (editing && editing !== 'new') await templatesApi.update(tenantId, editing.id, data)
    else await templatesApi.create(tenantId, data)
    toast({ title: 'Template saved' })
    changed()
  }

  if (editing) {
    const template = editing === 'new' ? null : editing
    return (
      <TemplateEditor template={template} readOnly={!writable} onSave={save} onCancel={() => setEditing(null)}
        onDelete={async () => {
          if (template && await confirmAction(
            'Delete this template? This can’t be undone. Pushes already started keep their commands.', template.name)) remove.mutate(template.id)
        }} />
    )
  }

  const all = templates.data ?? []
  const tags = [...new Set(all.flatMap(t => t.tags))].sort()
  const chosen = tags.includes(tag) ? tag : ''
  const closeRun = () => { setRun(null); void runs.refetch() }

  return (
    <>
      <PageHeader>Templates</PageHeader>
      <p className="mt-2 text-text-secondary">RouterOS commands you write once and push to many routers.</p>
      {writable && all.length > 0 && <Button className="mt-5" onClick={() => setEditing('new')}>New template</Button>}

      {tags.length > 1 && (
        <div className="mt-5 flex flex-wrap gap-1.5" role="group" aria-label="Show templates tagged">
          {['', ...tags].map(t => (
            <Button key={t} size="sm" variant={t === chosen ? 'secondary' : 'ghost'} aria-pressed={t === chosen} onClick={() => setTag(t)}>
              {t || 'All'}
            </Button>
          ))}
        </div>
      )}

      {open.isError && <p role="alert" className="mt-4 text-error">{getErrorMessage(open.error, 'The template did not open.')}</p>}
      <div className="mt-5">
        {templates.isError ? (
          <p role="alert">
            {getErrorMessage(templates.error, 'The templates did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void templates.refetch()}>Try again</Button>
          </p>
        ) : !templates.data ? (
          <p role="status" className="text-text-secondary">Loading templates…</p>
        ) : !all.length ? (
          <div className="rounded-lg border border-border bg-panel p-6">
            <p>No templates yet.</p>
            {writable && <Button className="mt-4" onClick={() => setEditing('new')}>New template</Button>}
          </div>
        ) : (
          <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
            {all.filter(t => !chosen || t.tags.includes(chosen)).map(t => (
              <li key={t.id} className="flex items-center gap-4 pr-6 hover:bg-elevated/60">
                <button type="button" className="min-w-0 flex-1 py-3.5 pl-6 text-left [overflow-wrap:anywhere]" disabled={open.isPending}
                  onClick={() => open.mutate({ id: t.id })}>
                  <span className="block font-medium">{t.name}</span>{' '}
                  <span className="mt-0.5 block text-sm text-text-secondary">
                    {t.description || (t.variable_count ? 'Asks for ' + counted(t.variable_count, 'value', 'values') : 'Asks for nothing')}
                  </span>
                </button>
                <span className="text-sm text-text-muted max-sm:hidden">{formatDate(t.updated_at)}</span>
                {writable && (
                  <Button size="sm" variant="secondary" aria-label={'Push ' + t.name} disabled={open.isPending}
                    onClick={() => open.mutate({ id: t.id, push: true })}>Push…</Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      {runs.isError && (
        <p role="alert" className="mt-8 text-sm">
          Recent pushes did not load. <Button size="sm" variant="secondary" onClick={() => void runs.refetch()}>Try again</Button>
        </p>
      )}
      {!!runs.data?.length && (
        <section className="mt-8 text-sm" aria-labelledby="recent-pushes">
          <h2 id="recent-pushes" className="mb-2 font-semibold">Recent pushes</h2>
          <ul className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">
            {runs.data.map(r => (
              <li key={r.id}>
                <button type="button" className="flex w-full flex-wrap items-center gap-x-4 px-6 py-3 text-left hover:bg-elevated/60" onClick={() => setRun(r.id)}>
                  <span className="min-w-0 flex-1 font-medium [overflow-wrap:anywhere]">{r.name ?? 'Deleted template'}</span>{' '}
                  <span className={r.remaining ? 'text-warning' : 'text-text-secondary'}>
                    {r.remaining ? `${r.remaining} of ${r.total} left` : counted(r.total, 'device', 'devices')}
                  </span>{' '}
                  <span className="text-text-muted">{formatDateTime(r.created_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {run && (
        <Dialog open onOpenChange={closeRun}>
          <DialogContent className="max-h-[85vh] max-w-2xl overflow-y-auto">
            <DialogTitle>Template push</DialogTitle>
            <PushProgressPanel tenantId={tenantId} rolloutId={run} onClose={closeRun} />
          </DialogContent>
        </Dialog>
      )}
      {pushing && (
        <TemplatePushWizard open tenantId={tenantId} template={pushing} onClose={() => { setPushing(null); void runs.refetch() }} />
      )}
    </>
  )
}
