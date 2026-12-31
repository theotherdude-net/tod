import { lazy, Suspense } from 'react'
import { useFactor } from '@/lib/mfa'

const FactorHost = lazy(async () => ({ default: (await import('./FactorHost')).FactorHost }))

export function Verification() {
  const active = useFactor(state => !!state.current)
  return active && (
    <Suspense fallback={<p role="status" className="sr-only">Opening verification…</p>}>
      <FactorHost />
    </Suspense>
  )
}
