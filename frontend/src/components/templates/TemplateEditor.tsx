import { useId, useMemo, useState } from 'react'
import { Trash2, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { confirmAction } from '@/components/ui/confirm-action'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect } from '@/components/ui/native-select'
import { PageHeader } from '@/components/ui/page-header'
import { getErrorMessage } from '@/lib/errors'
import type { TemplateCreateData, TemplateResponse, VariableDef } from '@/lib/templatesApi'
import { usedValues } from './usedValues'

const KINDS: [VariableDef['type'], string][] = [
  ['string', 'Text'], ['ip', 'IP address'], ['subnet', 'Subnet'], ['integer', 'Number'], ['boolean', 'Yes or no'],
]
const blank = (name: string): VariableDef => ({ name, type: 'string', default: null, description: null })

export function TemplateEditor({ template, readOnly = false, onSave, onDelete, onCancel }: {
  template?: TemplateResponse | null
  readOnly?: boolean
  onSave: (data: TemplateCreateData) => Promise<void>
  onDelete?: () => void
  onCancel: () => void
}) {
  const id = useId()
  const [name, setName] = useState(template?.name ?? '')
  const [description, setDescription] = useState(template?.description ?? '')
  const [content, setContent] = useState(template?.content ?? '')
  const [tags, setTags] = useState(template?.tags.join(', ') ?? '')
  const [listed, setListed] = useState<VariableDef[]>(template?.variables.filter(v => v.name !== 'device') ?? [])
  const [touched, setTouched] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // A value the commands use is on the list whether or not anyone added it.
  const used = useMemo(() => usedValues(content), [content])
  const values = [...listed, ...used.filter(n => !listed.some(v => v.name === n)).map(blank)]
  const change = (index: number, part: Partial<VariableDef>) => {
    setTouched(true)
    setListed(values.map((v, i) => (i === index ? { ...v, ...part } : v)))
  }
  const edit = (set: (value: string) => void) => (e: { target: { value: string } }) => {
    setTouched(true)
    set(e.target.value)
  }

  const cancel = async () => {
    if (!touched || await confirmAction('Discard your changes to this template?')) onCancel()
  }
  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim() || !content.trim()) {
      setError(name.trim() ? 'Add the commands this template sends.' : 'Give the template a name.')
      return
    }
    setSaving(true)
    setError(null)
    try {
      await onSave({
        name: name.trim(),
        description: description.trim() || undefined,
        content,
        variables: values.filter(v => v.name.trim()),
        tags: [...new Set(tags.split(',').map(t => t.trim()).filter(Boolean))],
      })
    } catch (err) {
      setError(getErrorMessage(err, 'The template was not saved.'))
      setSaving(false)
    }
  }

  return (
    <form onSubmit={e => void save(e)}>
      <PageHeader>{template ? template.name : 'New template'}</PageHeader>
      <div className="mt-6 space-y-6 rounded-lg border border-border bg-panel p-6">
        <div className="grid gap-6 md:grid-cols-2">
          <div>
            <Label htmlFor={id + 'name'}>Name</Label>
            <Input id={id + 'name'} className="mt-2" value={name} onChange={edit(setName)} readOnly={readOnly} />
          </div>
          <div>
            <Label htmlFor={id + 'tags'}>Tags, separated by commas</Label>
            <Input id={id + 'tags'} className="mt-2" value={tags} onChange={edit(setTags)} readOnly={readOnly} />
          </div>
        </div>
        <div>
          <Label htmlFor={id + 'description'}>What it does</Label>
          <Input id={id + 'description'} className="mt-2" value={description} onChange={edit(setDescription)} readOnly={readOnly} />
        </div>
        <div>
          <Label htmlFor={id + 'content'}>Commands</Label>
          <textarea id={id + 'content'} rows={10} spellCheck={false} value={content} onChange={edit(setContent)} readOnly={readOnly}
            aria-describedby={id + 'help'}
            placeholder={'/system identity set name={{ device.hostname }}\n/ip dns set servers={{ dns }}'}
            className="mt-2 w-full resize-y rounded-inset border border-border bg-background p-3 font-mono text-sm leading-relaxed text-text-primary placeholder:text-text-muted" />
          <p id={id + 'help'} className="mt-2 text-sm text-text-secondary">
            Write {'{{ dns }}'} where a value goes and TOD asks for it at every push. It fills in{' '}
            {'{{ device.hostname }}'}, {'{{ device.ip }}'} and {'{{ device.model }}'} itself.
          </p>
        </div>

        {values.length > 0 && (
          <div>
            <h2 id={id + 'values'} className="font-semibold">Values</h2>
            <ul aria-labelledby={id + 'values'} className="mt-2 divide-y divide-border-subtle border-y border-border-subtle">
              {values.map((v, i) => (
                <li key={i} className="flex flex-wrap items-center gap-2 py-2.5">
                  <Input aria-label="Value name" className="w-36 flex-none font-mono" value={v.name} readOnly={readOnly || used.includes(v.name)}
                    onChange={e => change(i, { name: e.target.value })} />
                  <NativeSelect aria-label={'Kind of ' + v.name} value={v.type} disabled={readOnly}
                    onChange={e => change(i, { type: e.target.value as VariableDef['type'] })}>
                    {KINDS.map(([kind, word]) => <option key={kind} value={kind}>{word}</option>)}
                  </NativeSelect>
                  <Input aria-label={'Default for ' + v.name} placeholder="Default" className="w-36 flex-none" value={v.default ?? ''} readOnly={readOnly}
                    onChange={e => change(i, { default: e.target.value || null })} />
                  <Input aria-label={'Explain ' + v.name} placeholder="What to enter" className="min-w-40 flex-1" value={v.description ?? ''} readOnly={readOnly}
                    onChange={e => change(i, { description: e.target.value || null })} />
                  {!readOnly && !used.includes(v.name) && (
                    <Button type="button" variant="ghost" size="icon" aria-label={'Remove ' + v.name}
                      onClick={() => { setTouched(true); setListed(values.filter((_, at) => at !== i)) }}>
                      <X className="size-4" />
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {!readOnly && (
          <Button type="button" variant="ghost" size="sm" onClick={() => { setTouched(true); setListed([...values, blank('')]) }}>
            Add a value by hand
          </Button>
        )}

        {error && <p role="alert" className="text-sm text-error">{error}</p>}
        <div className="flex flex-wrap items-center gap-2">
          {!readOnly && <Button type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save'}</Button>}
          <Button type="button" variant="secondary" disabled={saving} onClick={() => void cancel()}>{readOnly ? 'Back' : 'Cancel'}</Button>
          {template && !readOnly && onDelete && (
            <Button type="button" variant="ghost" className="ml-auto text-error" disabled={saving} onClick={onDelete}>
              <Trash2 className="size-4" /> Delete
            </Button>
          )}
        </div>
      </div>
    </form>
  )
}
