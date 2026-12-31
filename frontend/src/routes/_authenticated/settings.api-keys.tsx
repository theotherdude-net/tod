import { createFileRoute, Link } from '@tanstack/react-router'
import { ApiKeysPage } from '@/components/settings/ApiKeysPage'
import { SettingsSubpage } from '@/components/settings/SettingsSubpage'

export const Route = createFileRoute('/_authenticated/settings/api-keys')({
  component: ApiKeysRoute,
})

function ApiKeysRoute() {
  return (
    <SettingsSubpage purpose="manage TOD API keys">
      {tenantId => (
        <>
          <ApiKeysPage key={tenantId} tenantId={tenantId} />
          <p className="mt-6 text-sm text-text-muted">
            These keys give applications access to TOD. For device logins and UniFi setup, open{' '}
            <Link className="text-accent hover:underline" to="/settings/credentials">Device credentials</Link>.
          </p>
        </>
      )}
    </SettingsSubpage>
  )
}
