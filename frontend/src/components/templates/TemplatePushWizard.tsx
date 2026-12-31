import { useImpact } from '@/hooks/useImpact'
import { GatewayImpact } from '../operations/BulkRun'
/**
 * TemplatePushWizard -- multi-step dialog for pushing a template to devices.
 * Steps: Target Selection -> Variable Input -> Preview -> Confirm & Push -> Progress
 */

import { useState } from 'react'
import { useQuery, useMutation } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight, Loader2, AlertTriangle, Play } from 'lucide-react'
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
import { cn, counted } from '@/lib/utils'
import { getErrorMessage } from '@/lib/errors'
import { RouterChoice } from '../operations/RouterChoice'
import {
  templatesApi,
  type TemplateResponse,
} from '@/lib/templatesApi'
import { routerTargets } from '@/lib/routerTargets'
import { deviceGroupsApi } from '@/lib/api'
import { PushProgressPanel } from './PushProgressPanel'

/** What each value starts as. An unticked box means false, and says so. */
function startingValues(template: TemplateResponse) {
  return Object.fromEntries(template.variables.flatMap(v =>
    v.default ? [[v.name, v.default]] : v.type === 'boolean' ? [[v.name, 'false']] : []))
}

interface TemplatePushWizardProps {
  open: boolean
  onClose: () => void
  tenantId: string
  template: TemplateResponse
}

type WizardStep = 'targets' | 'variables' | 'preview' | 'confirm' | 'progress'

export function TemplatePushWizard({ open, onClose, tenantId, template }: TemplatePushWizardProps) {
  const [step, setStep] = useState<WizardStep>('targets')
  const [selectedDeviceIds, setSelectedDeviceIds] = useState<Set<string>>(new Set())
  const [variables, setVariables] = useState<Record<string, string>>(() => startingValues(template))
  // A value left empty is not sent, so the server can say it is missing instead of pushing a blank.
  const given = Object.fromEntries(Object.entries(variables).filter(([, value]) => value !== ''))
  const [previewDevice, setPreviewDevice] = useState<string | null>(null)
  const [previews, setPreviews] = useState<Record<string, string>>({})
  const [rolloutId, setRolloutId] = useState<string | null>(null)

  // Fetch devices
  const [typed, setTyped] = useState('')
  const { data: devices, isError: listFailed, error: listError, refetch } = useQuery({
    queryKey: ['router-targets', tenantId],
    queryFn: ({ signal }) => routerTargets(tenantId, signal),
    select: items => items.filter(d => d.status === 'online'),
    enabled: open,
    retry: false,
  })

  // Fetch groups
  const { data: groups } = useQuery({
    queryKey: ['device-groups', tenantId],
    queryFn: () => deviceGroupsApi.list(tenantId),
    enabled: open,
  })

  // Preview mutation
  const previewMutation = useMutation({
    mutationFn: async ({ deviceId }: { deviceId: string }) => {
      const preview = await templatesApi.preview(tenantId, template.id, deviceId, given)
      if (!preview.rendered.trim()) throw new Error('The template rendered no commands.')
      return preview
    },
    onSuccess: (data, { deviceId }) => {
      setPreviews((prev) => ({ ...prev, [deviceId]: data.rendered }))
    },
  })

  // Push mutation
  const pushMutation = useMutation({
    mutationFn: () =>
      templatesApi.push(tenantId, template.id, Array.from(selectedDeviceIds), given),
    onSuccess: (data) => {
      setRolloutId(data.rollout_id)
      setStep('progress')
    },
  })

  const selectedDevices = devices?.filter((d) => selectedDeviceIds.has(d.id)) ?? []
  const impactIds=Array.from(selectedDeviceIds)
  const impact=useImpact(tenantId,impactIds,open && step==='confirm')

  const goToPreview = () => {
    setTyped('')
    setPreviews({})
    previewMutation.reset()
    setStep('preview')
    // Trigger preview for first selected device
    if (selectedDevices.length > 0) {
      const firstId = selectedDevices[0].id
      setPreviewDevice(firstId)
      previewMutation.mutate({ deviceId: firstId })
    }
  }

  const selectPreviewDevice = (deviceId: string) => {
    setPreviewDevice(deviceId)
    if (!previews[deviceId]) {
      previewMutation.mutate({ deviceId })
    }
  }

  const handleClose = () => {
    setTyped('')
    setStep('targets')
    setSelectedDeviceIds(new Set())
    setVariables(startingValues(template))
    setPreviews({})
    setRolloutId(null)
    onClose()
  }

  const ready = !listFailed && !previewMutation.isPending && !previewMutation.isError &&
    selectedDevices.length > 0 && selectedDevices.length === selectedDeviceIds.size &&
    selectedDevices.every(d => previews[d.id]?.trim())
  const userVars = template.variables.filter((v) => v.name !== 'device')
  const steps = userVars.length ? ['targets', 'variables', 'preview', 'confirm'] : ['targets', 'preview', 'confirm']

  return (
    <Dialog open={open} onOpenChange={(o) => !o && !pushMutation.isPending && !previewMutation.isPending && handleClose()}>
      <DialogContent className="max-w-2xl max-h-[85vh] overflow-y-auto bg-panel border-border text-text-primary">
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-baseline gap-x-3">
            Push Template: {template.name}
            {step !== 'progress' && (
              <span className="text-sm text-text-muted font-normal">
                Step {steps.indexOf(step) + 1} of {steps.length}
              </span>
            )}
          </DialogTitle>
        </DialogHeader>

        {/* Step 1: Target Selection */}
        {step === 'targets' && (
          <div className="space-y-4">
            {listFailed ? (
              <p role="alert" className="text-sm">
                {getErrorMessage(listError, 'The device list did not load.')}{' '}
                <Button size="sm" variant="secondary" onClick={() => void refetch()}>Try again</Button>
              </p>
            ) : (
              <>
                <p className="text-sm text-text-secondary">Select online RouterOS devices.</p>
                {devices
                  ? <RouterChoice hideStatus devices={devices} groups={groups} selected={selectedDeviceIds} onChange={setSelectedDeviceIds} />
                  : <p role="status" className="text-sm text-text-secondary">Loading devices…</p>}
              </>
            )}

            <div className="flex justify-end">
              <Button
                size="sm"
               
                disabled={!selectedDevices.length || selectedDevices.length !== selectedDeviceIds.size}
                onClick={() => userVars.length ? setStep('variables') : goToPreview()}
              >
                Next
                <ChevronRight className="h-3 w-3" />
              </Button>
            </div>
          </div>
        )}

        {/* Step 2: Variable Input */}
        {step === 'variables' && (
          <div className="space-y-4">
            <p className="text-sm text-text-secondary">
              Provide values for template variables. Auto-populated: {'{{ device.hostname }}'}, {'{{ device.ip }}'} and {'{{ device.model }}'}.
            </p>
            {userVars.map((v) => {
              const id = 'push-value-' + v.name
              const set = (value: string) => setVariables((prev) => ({ ...prev, [v.name]: value }))
              return (
                <div key={v.name}>
                  {v.type === 'boolean' ? (
                    <label className="flex cursor-pointer items-center gap-3 text-sm">
                      <Checkbox checked={['true', 'yes', '1'].includes((variables[v.name] ?? '').toLowerCase())} onCheckedChange={(c) => set(c ? 'true' : 'false')} />
                      <span className="font-mono">{v.name}</span>
                    </label>
                  ) : (
                    <>
                      <Label htmlFor={id} className="font-mono">{v.name}</Label>
                      <Input
                        id={id}
                        className="mt-2 font-mono"
                        aria-describedby={v.description ? id + '-about' : undefined}
                        value={variables[v.name] ?? ''}
                        onChange={(e) => set(e.target.value)}
                        placeholder={{ ip: '192.0.2.1', subnet: '192.0.2.0/24', integer: '0', string: '' }[v.type]}
                        inputMode={v.type === 'integer' ? 'numeric' : undefined}
                      />
                    </>
                  )}
                  {v.description && <p id={id + '-about'} className="mt-1 text-sm text-text-muted">{v.description}</p>}
                </div>
              )
            })}

            <div className="flex justify-between">
              <Button
                variant="outline"
                size="sm"
               
                onClick={() => setStep('targets')}
              >
                <ChevronLeft className="h-3 w-3" />
                Back
              </Button>
              <Button size="sm" onClick={goToPreview}>
                Next
                <ChevronRight className="h-3 w-3" />
              </Button>
            </div>
          </div>
        )}

        {/* Step 3: Preview */}
        {step === 'preview' && (
          <div className="space-y-4">
            <div className="text-sm text-text-secondary">
              Preview the rendered template for each device.
            </div>

            <div className="flex gap-2 flex-wrap">
              {selectedDevices.map((d) => (
                <button
                  key={d.id}
                  disabled={previewMutation.isPending} onClick={() => selectPreviewDevice(d.id)}
                  className={cn(
                    'text-sm px-2 py-1 rounded transition-colors',
                    previewDevice === d.id
                      ? 'bg-elevated text-text-primary'
                      : 'bg-panel text-text-secondary hover:text-text-secondary',
                  )}
                >
                  {d.hostname}
                </button>
              ))}
            </div>

            {previewDevice && previews[previewDevice] && (
              <pre className="text-sm font-mono bg-background border border-border rounded-inset p-3 text-text-primary overflow-x-auto max-h-64 whitespace-pre-wrap">
                {previews[previewDevice]}
              </pre>
            )}

            {previewDevice && !previews[previewDevice] && previewMutation.isPending && (
              <div className="flex items-center justify-center py-8 text-text-muted">
                <Loader2 className="h-4 w-4 animate-spin mr-2" />
                Loading preview...
              </div>
            )}

            <p>Review each target before continuing. {selectedDevices.filter(d => previews[d.id]?.trim()).length} of {selectedDevices.length} previews loaded.</p>
            {previewMutation.isError && (
              <div className="text-sm text-error bg-error/10 rounded px-3 py-2">
                Preview failed: {getErrorMessage(previewMutation.error, 'The server gave no reason')}. Select the device again to retry.
              </div>
            )}

            <div className="flex justify-between">
              <Button
                variant="outline"
                size="sm"
               
                disabled={previewMutation.isPending} onClick={() => setStep(userVars.length > 0 ? 'variables' : 'targets')}
              >
                <ChevronLeft className="h-3 w-3" />
                Back
              </Button>
              <Button size="sm" disabled={!ready} onClick={() => setStep('confirm')}>
                Next
                <ChevronRight className="h-3 w-3" />
              </Button>
            </div>
          </div>
        )}

        {/* Step 4: Confirm & Push */}
        {step === 'confirm' && (
          <div className="space-y-4">
            <div className="rounded-lg border border-warning/20 bg-warning/5 p-3 flex gap-2">
              <AlertTriangle className="h-4 w-4 text-warning flex-shrink-0 mt-0.5" />
              <div className="text-sm text-warning leading-relaxed">
                This will push configuration to <strong>{counted(selectedDeviceIds.size, 'device', 'devices')}</strong>.
                Each device will be backed up before changes are applied. The push runs inside a
                RouterOS safe-mode session, so if a device stops answering it reverts to its
                previous config on its own, without rebooting.
              </div>
            </div>

            <div className="space-y-2">
              <div className="text-sm text-text-secondary">Template: {template.name}</div>
              <div className="space-y-3 text-sm text-text-secondary">
                <ul>{selectedDevices.map(d => <li key={d.id}>{d.hostname} · {d.ip_address}</li>)}</ul>
                <GatewayImpact impact={impact.data} failed={impact.isError} ids={impactIds}/>
                <label>Type {selectedDevices.length} to confirm
                  <Input value={typed} onChange={e => setTyped(e.target.value)} />
                </label>
              </div>
              {Object.entries(given).length > 0 && (
                <div className="text-sm text-text-secondary">
                  Variables:{' '}
                  {Object.entries(given)
                    .map(([k, v]) => `${k}=${v}`)
                    .join(', ')}
                </div>
              )}
            </div>

            <div className="flex justify-between">
              <Button
                variant="outline"
                size="sm"
               
                onClick={() => setStep('preview')}
              >
                <ChevronLeft className="h-3 w-3" />
                Back
              </Button>
              <Button
                size="sm"
               
                onClick={() => pushMutation.mutate()}
                disabled={!impact.isSuccess || impact.isFetching || !ready || typed !== String(selectedDevices.length) || pushMutation.isPending}
              >
                {pushMutation.isPending ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <Play className="h-3 w-3" />
                )}
                Push to {counted(selectedDeviceIds.size, 'device', 'devices')}
              </Button>
            </div>

            {pushMutation.isError && (
              <div className="text-sm text-error bg-error/10 rounded px-3 py-2">
                Push failed: {getErrorMessage(pushMutation.error, 'The server gave no reason')}
              </div>
            )}
          </div>
        )}

        {/* Step 5: Progress */}
        {step === 'progress' && rolloutId && (
          <PushProgressPanel tenantId={tenantId} rolloutId={rolloutId} onClose={handleClose} />
        )}
      </DialogContent>
    </Dialog>
  )
}
