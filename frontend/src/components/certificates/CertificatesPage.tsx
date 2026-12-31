import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { DeviceLink } from '@/components/ui/device-link'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { PageHeader } from '@/components/ui/page-header'
import { toast } from '@/components/ui/toast'
import { isSuperAdmin, isTenantAdmin, useAuth } from '@/lib/auth'
import { certificatesApi, type CAResponse, type DeviceCertResponse } from '@/lib/certificatesApi'
import { getErrorMessage } from '@/lib/errors'
import { useUIStore } from '@/lib/store'
import { formatDate } from '@/lib/utils'
import { currentCerts, daysLeft, inUse, stateOf } from './certificateState'
import { InstallDialog } from './InstallDialog'

type Asked = { change: 'renew' | 'revoke'; cert: DeviceCertResponse }

function ChangeDialog({ tenantId, asked: { change, cert }, onClose }: { tenantId: string; asked: Asked; onClose: () => void }) {
  const client = useQueryClient()
  const [typed, setTyped] = useState('')
  const revoke = change === 'revoke'
  const name = cert.common_name
  const run = useMutation({
    mutationFn: async () => {
      if (revoke) return void await certificatesApi.revokeCert(cert.id, tenantId)
      const result = await certificatesApi.rotateCert(cert.id, tenantId)
      if (!result.success) throw new Error(result.error ?? 'The router gave no reason.')
    },
    onSuccess: () => {
      toast({ title: revoke ? 'Certificate revoked' : 'Certificate renewed' })
      onClose()
    },
    onSettled: () => {
      for (const key of ['deviceCerts', 'devices', 'device']) void client.invalidateQueries({ queryKey: [key] })
    },
  })
  return (
    <Dialog open onOpenChange={open => !open && !run.isPending && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader><DialogTitle>{revoke ? 'Revoke' : 'Renew'} the certificate of {name}?</DialogTitle></DialogHeader>
        <div className="space-y-5 text-sm">
          <DialogDescription>
            {revoke
              ? 'This can’t be undone. TOD stops verifying this router’s identity until you install a new certificate.'
              : 'TOD signs a new certificate and installs it on the router. The old one is retired.'}
          </DialogDescription>
          {revoke && (
            <div>
              <Label htmlFor="cert-confirm">Type {name} to confirm</Label>
              <Input id="cert-confirm" className="mt-2" autoComplete="off" value={typed} onChange={e => setTyped(e.target.value)} />
            </div>
          )}
          {run.isError && <p role="alert" className="text-error">{getErrorMessage(run.error, 'That did not go through.')}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="secondary" disabled={run.isPending} onClick={onClose}>Cancel</Button>
            <Button variant={revoke ? 'destructive' : 'default'} disabled={run.isPending || (revoke && typed !== name)} onClick={() => run.mutate()}>
              {run.isPending ? 'Working…' : revoke ? 'Revoke certificate' : 'Renew certificate'}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function Authority({ ca, tenantId }: { ca: CAResponse; tenantId: string }) {
  const download = useMutation({
    mutationFn: async () => {
      const url = URL.createObjectURL(new Blob([await certificatesApi.getCACertPEM(tenantId)], { type: 'application/x-pem-file' }))
      Object.assign(document.createElement('a'), { href: url, download: 'portal-ca.pem' }).click()
      URL.revokeObjectURL(url)
    },
    onError: err => toast({ title: 'The certificate did not download', description: getErrorMessage(err), variant: 'destructive' }),
  })
  const expired = daysLeft(ca) <= 0
  return (
    <section className="mt-8 text-sm" aria-labelledby="authority">
      <h2 id="authority" className="mb-2 font-semibold">Your certificate authority</h2>
      <div className="flex flex-wrap items-start gap-4 rounded-lg border border-border bg-panel px-6 py-4">
        <div className="min-w-0 flex-1 basis-64 [overflow-wrap:anywhere]">
          <p className="font-medium">{ca.common_name}</p>
          <p className={expired ? 'mt-0.5 text-error' : 'mt-0.5 text-text-secondary'}>
            {expired ? 'Expired' : 'Valid until'} {formatDate(ca.not_valid_after)}
          </p>
          <p className="mt-2 text-text-muted">SHA-256 fingerprint</p>
          <p className="font-mono text-xs text-text-secondary">{ca.fingerprint_sha256}</p>
          <p className="mt-2 text-text-muted">Serial number</p>
          <p className="font-mono text-xs text-text-secondary">{ca.serial_number}</p>
        </div>
        <Button variant="secondary" size="sm" disabled={download.isPending} onClick={() => download.mutate()}>Download</Button>
      </div>
    </section>
  )
}

function OrganizationCertificates({ tenantId, admin }: { tenantId: string; admin: boolean }) {
  const client = useQueryClient()
  const [installing, setInstalling] = useState(false)
  const [asked, setAsked] = useState<Asked | null>(null)
  const ca = useQuery({ queryKey: ['ca', tenantId], queryFn: () => certificatesApi.getCA(tenantId), retry: false })
  const certs = useQuery({
    queryKey: ['deviceCerts', tenantId],
    queryFn: () => certificatesApi.getDeviceCerts(undefined, tenantId),
    enabled: !!ca.data,
    retry: false,
  })
  const create = useMutation({
    mutationFn: () => certificatesApi.createCA(undefined, undefined, tenantId),
    onSuccess: () => void client.invalidateQueries({ queryKey: ['ca', tenantId] }),
  })

  const broken = [ca, certs].find(q => q.isError && q.data === undefined)
  if (broken) {
    return (
      <p role="alert" className="mt-6">
        {getErrorMessage(broken.error, 'The certificates did not load.')}{' '}
        <Button size="sm" variant="secondary" onClick={() => void broken.refetch()}>Try again</Button>
      </p>
    )
  }
  if (ca.data === undefined) return <p role="status" className="mt-6 text-text-secondary">Loading certificates…</p>
  if (!ca.data) {
    return (
      <div className="mt-6 rounded-lg border border-border bg-panel p-6">
        <p>To begin, TOD needs a certificate authority for this organization. It signs a certificate for each router.</p>
        {admin
          ? <Button className="mt-4" disabled={create.isPending} onClick={() => create.mutate()}>{create.isPending ? 'Creating…' : 'Create authority'}</Button>
          : <p className="mt-2 text-text-secondary">An administrator can create it.</p>}
        {create.isError && <p role="alert" className="mt-3 text-error">{getErrorMessage(create.error, 'The authority was not created.')}</p>}
      </div>
    )
  }
  const rows = currentCerts(certs.data ?? [])
  return (
    <>
      {admin && <div className="mt-5"><Button disabled={!certs.data} onClick={() => setInstalling(true)}>Install certificates…</Button></div>}
      {!certs.data ? <p role="status" className="mt-6 text-text-secondary">Loading certificates…</p>
        : !rows.length ? <p className="mt-6 text-text-secondary">No router has a certificate from TOD yet.</p> : (
          <ul className="mt-6 divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel text-sm">
            {rows.map(cert => {
              const [words, color] = stateOf(cert)
              return (
                <li key={cert.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3">
                  <div className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
                    <span className="font-medium"><DeviceLink tenantId={tenantId} deviceId={cert.device_id}>{cert.common_name}</DeviceLink></span>{' '}
                    <span className="block text-text-muted" title={cert.fingerprint_sha256}>
                      Valid until {formatDate(cert.not_valid_after)}{cert.deployed_at && `, installed ${formatDate(cert.deployed_at)}`}
                    </span>
                  </div>
                  <span className={color}>{words}</span>
                  {admin && inUse(cert) && (
                    <span className="flex gap-1">
                      <Button size="sm" variant="secondary" aria-label={'Renew ' + cert.common_name} onClick={() => setAsked({ change: 'renew', cert })}>Renew</Button>
                      <Button size="sm" variant="ghost" aria-label={'Revoke ' + cert.common_name} onClick={() => setAsked({ change: 'revoke', cert })}>Revoke</Button>
                    </span>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      <Authority ca={ca.data} tenantId={tenantId} />
      {installing && certs.data && <InstallDialog tenantId={tenantId} certs={certs.data} onClose={() => setInstalling(false)} />}
      {asked && <ChangeDialog tenantId={tenantId} asked={asked} onClose={() => setAsked(null)} />}
    </>
  )
}

export function CertificatesPage() {
  const { user } = useAuth()
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  return (
    <>
      <PageHeader>Certificates</PageHeader>
      <p className="mt-2 text-text-secondary">
        {tenantId
          ? 'A certificate lets TOD be sure it is talking to your router and not something pretending to be it. This feature is experimental.'
          : 'Select an organization in the header to manage certificates.'}
      </p>
      {tenantId && <OrganizationCertificates key={tenantId} tenantId={tenantId} admin={isTenantAdmin(user)} />}
    </>
  )
}
