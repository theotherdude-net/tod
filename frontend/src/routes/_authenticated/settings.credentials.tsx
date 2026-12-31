import { createFileRoute } from '@tanstack/react-router'
import { CredentialProfilesPage } from '@/components/settings/CredentialProfilesPage'
import { SettingsSubpage } from '@/components/settings/SettingsSubpage'

export const Route = createFileRoute('/_authenticated/settings/credentials')({
  component: CredentialProfilesRoute,
})

function CredentialProfilesRoute() {
  return (
    <SettingsSubpage purpose="manage device credentials">
      {tenantId => <CredentialProfilesPage key={tenantId} tenantId={tenantId} />}
    </SettingsSubpage>
  )
}
