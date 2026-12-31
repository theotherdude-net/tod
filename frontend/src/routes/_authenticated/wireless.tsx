import { createFileRoute } from '@tanstack/react-router'
import { WirelessPage } from '@/components/wireless/WirelessPage'
import { isSuperAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'

export const Route = createFileRoute('/_authenticated/wireless')({
  component: Wireless,
})

function Wireless() {
  const { user } = useAuth()
  const selected = useUIStore((s) => s.selectedTenantId)
  const tenantId = (isSuperAdmin(user) ? selected : user?.tenant_id) || null
  if (!tenantId && !isSuperAdmin(user)) return null
  return <WirelessPage key={tenantId ?? 'all'} tenantId={tenantId} />
}
