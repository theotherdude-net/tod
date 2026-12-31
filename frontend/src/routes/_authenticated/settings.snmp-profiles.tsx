import { createFileRoute } from '@tanstack/react-router'
import { SNMPProfileEditorPage } from '@/components/settings/SNMPProfileEditorPage'
import { SettingsSubpage } from '@/components/settings/SettingsSubpage'

export const Route = createFileRoute('/_authenticated/settings/snmp-profiles')({
  component: SNMPProfilesRoute,
})

function SNMPProfilesRoute() {
  return (
    <SettingsSubpage purpose="manage SNMP collection templates">
      {tenantId => <SNMPProfileEditorPage key={tenantId} tenantId={tenantId} />}
    </SettingsSubpage>
  )
}
