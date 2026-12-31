import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { deviceGroupsApi } from '@/lib/api'
import { certificatesApi, type DeviceCertResponse } from '@/lib/certificatesApi'
import { getErrorMessage } from '@/lib/errors'
import { routerTargets } from '@/lib/routerTargets'
import { counted } from '@/lib/utils'
import { RouterChoice } from '../operations/RouterChoice'
import { working } from './certificateState'

const TWO_YEARS = 730

export function InstallDialog({ tenantId, certs, onClose }: { tenantId: string; certs: DeviceCertResponse[]; onClose: () => void }) {
  const client = useQueryClient()
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [days, setDays] = useState(String(TWO_YEARS))
  const routers = useQuery({
    queryKey: ['router-targets', tenantId],
    queryFn: ({ signal }) => routerTargets(tenantId, signal),
    retry: false,
  })
  const groups = useQuery({ queryKey: ['device-groups', tenantId], queryFn: () => deviceGroupsApi.list(tenantId) })
  const done = new Set(certs.filter(c => working(c) || c.status === 'deploying').map(c => c.device_id))
  const waiting = routers.data?.filter(d => !done.has(d.id)) ?? []
  const ids = waiting.filter(d => selected.has(d.id)).map(d => d.id)
  // A certificate that is signed but not installed is used as it is, dates included.
  const signed = ids.length === 1 ? certs.find(c => c.device_id === ids[0] && c.status === 'issued') : undefined
  const validity = Number(days)

  const install = useMutation({
    mutationFn: async () => {
      if (ids.length > 1) return certificatesApi.bulkDeploy(ids, tenantId)
      const cert = signed ?? await certificatesApi.signCert(ids[0], validity, tenantId)
      return [await certificatesApi.deployCert(cert.id, tenantId)]
    },
    onSettled: () => {
      for (const key of ['deviceCerts', 'devices', 'device']) void client.invalidateQueries({ queryKey: [key] })
    },
  })
  const failed = install.data?.filter(r => !r.success) ?? []
  const amount = (n: number) => counted(n, 'router', 'routers')

  return (
    <Dialog open onOpenChange={open => !open && !install.isPending && onClose()}>
      <DialogContent className="max-h-[90dvh] max-w-2xl overflow-y-auto">
        <DialogHeader><DialogTitle>Install certificates</DialogTitle></DialogHeader>
        <div className="space-y-5 text-sm">
          {install.data ? (
            <>
              <p role="status">Installed on {amount(install.data.length - failed.length)}{failed.length > 0 && `. ${amount(failed.length)} failed:`}</p>
              {failed.length > 0 && (
                <ul className="divide-y divide-border-subtle border-y border-border-subtle">
                  {failed.map(r => (
                    <li key={r.device_id} className="py-2.5">
                      <span className="font-medium">{waiting.find(d => d.id === r.device_id)?.hostname ?? r.device_id}</span>{' '}
                      <span className="block text-text-secondary [overflow-wrap:anywhere]">{r.error ?? 'The router gave no reason.'}</span>
                    </li>
                  ))}
                </ul>
              )}
              <div className="flex justify-end"><Button onClick={onClose}>Close</Button></div>
            </>
          ) : install.isPending ? (
            <p role="status">Installing on {amount(ids.length)}, one at a time. This can take up to a minute for each router. Keep this open to see the result.</p>
          ) : routers.isError ? (
            <p role="alert">
              {getErrorMessage(routers.error, 'The device list did not load.')}{' '}
              <Button size="sm" variant="secondary" onClick={() => void routers.refetch()}>Try again</Button>
            </p>
          ) : !routers.data ? <p role="status" className="text-text-secondary">Loading devices…</p>
            : !waiting.length ? <p>{routers.data.length ? 'Every router has a working certificate.' : 'This organization has no RouterOS devices.'}</p> : (
              <>
                <RouterChoice devices={waiting} groups={groups.data} selected={selected} onChange={setSelected} />
                {ids.length === 1 && !signed && (
                  <div>
                    <Label htmlFor="cert-days">Valid for, in days</Label>
                    <Input id="cert-days" type="number" min={1} max={3650} className="mt-2 max-w-32" value={days} onChange={e => setDays(e.target.value)} />
                  </div>
                )}
                {ids.length > 1 && <p className="text-text-secondary">New certificates are valid for two years.</p>}
                {install.isError && (
                  <p role="alert" className="text-error">
                    {getErrorMessage(install.error, 'TOD lost track of the installation. It may still be running, so check the list before you try again.')}
                  </p>
                )}
                <div className="flex justify-end">
                  <Button disabled={!ids.length || !(validity >= 1 && validity <= 3650)} onClick={() => install.mutate()}>Install on {amount(ids.length)}</Button>
                </div>
              </>
            )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
