import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { sectorsApi, sitesApi, type SectorResponse, type SiteResponse } from '@/lib/api'
import { getErrorMessage } from '@/lib/errors'

type Fields = Record<string, string>
const text = (value: string) => value.trim() || null
const number = (value: string) => (value.trim() ? Number(value) : null)

/** A dialog of plain fields. It is mounted when opened, so it always starts from what it was given. */
function FormDialog({ title, start, save, onDelete, onClose, children }: {
  title: string
  start: Fields
  save: (values: Fields) => Promise<unknown>
  onDelete?: () => void
  onClose: () => void
  children: (field: (name: string, label: string, props?: React.ComponentProps<'input'>) => React.ReactNode) => React.ReactNode
}) {
  const [values, setValues] = useState(start)
  const saving = useMutation({ mutationFn: () => save(values), onSuccess: onClose })
  const field = (name: string, label: string, props?: React.ComponentProps<'input'>) => (
    <div>
      <Label htmlFor={'field-' + name}>{label}</Label>
      <Input id={'field-' + name} className="mt-2" {...props} value={values[name]} onChange={e => setValues({ ...values, [name]: e.target.value })} />
    </div>
  )
  return (
    <Dialog open onOpenChange={open => !open && !saving.isPending && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-lg overflow-y-auto">
        <DialogHeader><DialogTitle>{title}</DialogTitle></DialogHeader>
        <form className="space-y-5 text-sm" onSubmit={e => { e.preventDefault(); saving.mutate() }}>
          {children(field)}
          {saving.isError && <p role="alert" className="text-error">{getErrorMessage(saving.error, 'That was not saved.')}</p>}
          <div className="flex gap-2">
            {onDelete && <Button type="button" variant="ghost" className="mr-auto text-error" disabled={saving.isPending} onClick={onDelete}>Delete</Button>}
            <Button type="button" variant="secondary" className="ml-auto" disabled={saving.isPending} onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={saving.isPending || !values.name.trim()}>{saving.isPending ? 'Saving…' : 'Save'}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

const shown = (value: string | number | null | undefined) => (value == null ? '' : String(value))

export function SiteForm({ tenantId, site, onDelete, onClose }: {
  tenantId: string
  site?: SiteResponse
  onDelete?: () => void
  onClose: () => void
}) {
  const client = useQueryClient()
  return (
    <FormDialog title={site ? 'Edit site' : 'New site'} onDelete={onDelete} onClose={onClose}
      start={{
        name: shown(site?.name), address: shown(site?.address), latitude: shown(site?.latitude),
        longitude: shown(site?.longitude), elevation: shown(site?.elevation), notes: shown(site?.notes),
      }}
      save={async v => {
        const data = {
          name: v.name.trim(), address: text(v.address), latitude: number(v.latitude), longitude: number(v.longitude),
          elevation: number(v.elevation), notes: text(v.notes),
        }
        await (site ? sitesApi.update(tenantId, site.id, data) : sitesApi.create(tenantId, data))
        void client.invalidateQueries({ queryKey: ['sites', tenantId] })
      }}>
      {field => (
        <>
          {field('name', 'Name', { required: true, placeholder: 'North Ridge Tower' })}
          {field('address', 'Address')}
          <div>
            <div className="grid gap-4 sm:grid-cols-2">
              {field('latitude', 'Latitude', { type: 'number', step: 'any', min: -90, max: 90 })}
              {field('longitude', 'Longitude', { type: 'number', step: 'any', min: -180, max: 180 })}
            </div>
            <p className="mt-2 text-text-muted">With both, the site’s devices appear on the map.</p>
          </div>
          {field('elevation', 'Elevation, in meters', { type: 'number', step: 'any' })}
          {field('notes', 'Notes')}
        </>
      )}
    </FormDialog>
  )
}

export function SectorForm({ tenantId, siteId, sector, onDelete, onClose }: {
  tenantId: string
  siteId: string
  sector?: SectorResponse
  onDelete?: () => void
  onClose: () => void
}) {
  const client = useQueryClient()
  return (
    <FormDialog title={sector ? 'Edit sector' : 'New sector'} onDelete={onDelete} onClose={onClose}
      start={{ name: shown(sector?.name), azimuth: shown(sector?.azimuth), description: shown(sector?.description) }}
      save={async v => {
        const data = { name: v.name.trim(), azimuth: number(v.azimuth), description: text(v.description) }
        await (sector ? sectorsApi.update(tenantId, siteId, sector.id, data) : sectorsApi.create(tenantId, siteId, data))
        void client.invalidateQueries({ queryKey: ['sectors', tenantId, siteId] })
      }}>
      {field => (
        <>
          {field('name', 'Name', { required: true, placeholder: 'North' })}
          {field('azimuth', 'Azimuth, in degrees', { type: 'number', min: 0, max: 360 })}
          {field('description', 'Description')}
        </>
      )}
    </FormDialog>
  )
}
