import { useState, useEffect, useCallback } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Loader2, Router } from 'lucide-react'
import { tenantsApi } from '@/lib/api'
import type { TenantResponse, DeviceResponse } from '@/lib/api'
import { toast } from '@/components/ui/toast'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { AddDeviceForm } from '@/components/fleet/AddDeviceForm'
import { VerifyConnectivityStep } from '@/components/setup/VerifyConnectivityStep'
// Checkbox removed -- TLS is always on (port 8729)

type Step = 1 | 2 | 3 | 'complete'

const STEP_LABELS = ['Create Organization', 'Add Device', 'Verify']

// ---- Step Indicator ----

function StepIndicator({ currentStep }: { currentStep: Step }) {
  const stepNum = currentStep === 'complete' ? 4 : currentStep

  return (
    <div className="flex items-center justify-center gap-0 mb-8">
      {STEP_LABELS.map((label, idx) => {
        const num = idx + 1
        const isCompleted = stepNum > num
        const isCurrent = stepNum === num

        return (
          <div key={label} className="flex items-center">
            {idx > 0 && (
              <div
                className={`h-0.5 w-12 sm:w-16 ${
                  isCompleted ? 'bg-success' : 'bg-elevated'
                }`}
              />
            )}
            <div className="flex flex-col items-center gap-1.5">
              <div
                className={`flex h-8 w-8 items-center justify-center rounded-full text-sm font-medium transition-colors ${
                  isCompleted
                    ? 'bg-success text-primary-foreground'
                    : isCurrent
                      ? 'bg-accent text-primary-foreground'
                      : 'bg-elevated text-text-muted'
                }`}
              >
                {isCompleted ? (
                  <CheckCircle2 className="h-4 w-4" />
                ) : (
                  num
                )}
              </div>
              <span
                className={`text-xs whitespace-nowrap ${
                  isCurrent ? 'text-text-primary font-medium' : 'text-text-muted'
                }`}
              >
                {label}
              </span>
            </div>
          </div>
        )
      })}
    </div>
  )
}

// ---- Step 1: Create Tenant ----

interface Step1Props {
  onComplete: (tenant: TenantResponse) => void
}

function CreateTenantStep({ onComplete }: Step1Props) {
  const [name, setName] = useState('')
  const [contactEmail, setContactEmail] = useState('')
  const [isSubmitting, setIsSubmitting] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return

    setIsSubmitting(true)
    try {
      const tenant = await tenantsApi.create({
        name: name.trim(),
        contact_email: contactEmail.trim() || undefined,
      })
      toast({ title: `Organization "${tenant.name}" created` })
      onComplete(tenant)
    } catch (err: unknown) {
      const detail =
        (err as { response?: { data?: { detail?: string } } })?.response?.data
          ?.detail ?? 'Failed to create organization'
      toast({ title: detail, variant: 'destructive' })
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-5">
      <div>
        <h2 className="text-lg font-semibold text-text-primary">
          Create your first organization
        </h2>
        <p className="text-sm text-text-secondary mt-1">
          Organizations group devices by client or location.
        </p>
      </div>

      <div className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="tenant-name">Organization Name *</Label>
          <Input
            id="tenant-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Acme Corporation"
            autoFocus
          />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="tenant-email">Contact Email</Label>
          <Input
            id="tenant-email"
            type="email"
            value={contactEmail}
            onChange={(e) => setContactEmail(e.target.value)}
            placeholder="admin@acme.com (optional)"
          />
        </div>
      </div>

      <div className="flex items-center justify-end pt-2">
        <Button type="submit" disabled={isSubmitting || !name.trim()}>
          {isSubmitting ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              Creating...
            </>
          ) : (
            'Continue'
          )}
        </Button>
      </div>
    </form>
  )
}

// ---- Step 2: Add Device ----

interface Step2Props {
  tenantId: string
  onComplete: (device: DeviceResponse, discovered?: number) => void
  onSkip: () => void
}

function AddDeviceStep({ tenantId, onComplete, onSkip }: Step2Props) {
  return (
    <div className="space-y-5">
      <h2 className="text-lg font-semibold text-text-primary">Add your first device</h2>
      <AddDeviceForm
        tenantId={tenantId}
        open
        inline
        start="address"
        onAdded={onComplete}
        onClose={onSkip}
        cancelLabel="Skip"
        doneLabel="Go to Dashboard"
      />
    </div>
  )
}

// ---- Main SetupWizard ----

export function SetupWizard() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [step, setStep] = useState<Step>(1)
  const [tenantId, setTenantId] = useState<string | null>(null)
  const [deviceId, setDeviceId] = useState<string | null>(null)
  const [discovered, setDiscovered] = useState<number>()

  // On mount, check if a tenant already exists (e.g. user skipped step 2 and got redirected back)
  useEffect(() => {
    let cancelled = false
    tenantsApi.list().then((tenants) => {
      // Filter out System (Internal) tenant — only real customer tenants count
      const realTenants = tenants.filter(
        (t) => t.id !== '00000000-0000-0000-0000-000000000000',
      )
      if (!cancelled && realTenants.length > 0 && !tenantId) {
        setTenantId(realTenants[0].id)
        setStep(2)
      }
    }).catch(() => {})
    return () => { cancelled = true }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const goToDashboard = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ['tenants'] })
    void navigate({ to: '/' })
  }, [navigate, queryClient])

  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-4">
      <div className="w-full max-w-lg">
        {/* Logo / Title */}
        <div className="flex items-center justify-center gap-3 mb-6">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-accent/10">
            <Router className="h-6 w-6 text-accent" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-text-primary">The Other Dude</h1>
            <p className="text-xs text-text-muted">First-time Setup</p>
          </div>
        </div>

        {/* Step Indicator */}
        <StepIndicator currentStep={step} />

        {/* Card */}
        <div className="bg-panel border border-border rounded-lg p-8">
          {step === 1 && (
            <CreateTenantStep
              onComplete={(tenant) => {
                void queryClient.invalidateQueries({ queryKey: ['tenants'] })
                setTenantId(tenant.id)
                setStep(2)
              }}
            />
          )}

          {step === 2 && tenantId && (
            <AddDeviceStep
              tenantId={tenantId}
              onComplete={(device, found) => {
                setDiscovered(found)
                setDeviceId(device.id)
                setStep(3)
              }}
              onSkip={goToDashboard}
            />
          )}

          {step === 3 && tenantId && deviceId && (
            <VerifyConnectivityStep
              tenantId={tenantId}
              deviceId={deviceId}
              discovered={discovered}
              onComplete={goToDashboard}
              doneLabel="Go to Dashboard"
            />
          )}
        </div>
      </div>
    </div>
  )
}
