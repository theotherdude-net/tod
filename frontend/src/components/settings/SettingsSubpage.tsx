import type { ReactNode } from 'react'
import { Link } from '@tanstack/react-router'
import { isSuperAdmin, isTenantAdmin, useAuth } from '@/lib/auth'
import { useUIStore } from '@/lib/store'

/** A page reached from Settings: for administrators, and for one organization. */
export function SettingsSubpage({ purpose, children }: { purpose: string; children: (tenantId: string) => ReactNode }) {
  const { user } = useAuth()
  const { selectedTenantId } = useUIStore()
  const tenantId = isSuperAdmin(user) ? selectedTenantId : user?.tenant_id
  return (
    <>
      <p className="mb-3 text-sm"><Link to="/settings" className="text-accent hover:underline">All settings</Link></p>
      {!isTenantAdmin(user) ? <p>Only an administrator can {purpose}.</p>
        : !tenantId ? <p className="text-text-secondary">Select an organization in the header to {purpose}.</p>
          : children(tenantId)}
    </>
  )
}
