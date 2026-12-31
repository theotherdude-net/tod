/** The body of the device page: its tabs, and what the open one shows. */
import type { DeviceResponse } from '@/lib/api'
import { Configure } from './Configure'
import { DeviceTabs } from './DeviceTabs'
import { deviceTabs } from './deviceSections'

import { InternetSetupPanel } from './categories/InternetSetupPanel'
import { LanDhcpPanel } from './categories/LanDhcpPanel'
import { DnsSimplePanel } from './categories/DnsSimplePanel'
import { WifiSimplePanel } from './categories/WifiSimplePanel'
import { PortForwardingPanel } from './categories/PortForwardingPanel'
import { FirewallBasicsPanel } from './categories/FirewallBasicsPanel'
import { SystemSimplePanel } from './categories/SystemSimplePanel'

import { ConfigHistorySection } from '@/components/config/ConfigHistorySection'
import { InterfaceGauges } from '@/components/network/InterfaceGauges'
import { HealthTab } from '@/components/monitoring/HealthTab'
import { WirelessTab } from '@/components/monitoring/WirelessTab'
import { InterfacesTab } from '@/components/monitoring/InterfacesTab'
import { ConfigTab } from '@/components/config/ConfigTab'
import { InterfacesPanel } from '@/components/config/InterfacesPanel'
import { SwitchPortManager } from '@/components/config/SwitchPortManager'
import { FirewallPanel } from '@/components/config/FirewallPanel'
import { DnsPanel } from '@/components/config/DnsPanel'
import { DhcpPanel } from '@/components/config/DhcpPanel'
import { DhcpClientPanel } from '@/components/config/DhcpClientPanel'
import { WifiPanel } from '@/components/config/WifiPanel'
import { QueuesPanel } from '@/components/config/QueuesPanel'
import { RoutesPanel } from '@/components/config/RoutesPanel'
import { AddressPanel } from '@/components/config/AddressPanel'
import { ArpPanel } from '@/components/config/ArpPanel'
import { PoolPanel } from '@/components/config/PoolPanel'
import { SystemPanel } from '@/components/config/SystemPanel'
import { UsersPanel } from '@/components/config/UsersPanel'
import { ServicesPanel } from '@/components/config/ServicesPanel'
import { ScriptsPanel } from '@/components/config/ScriptsPanel'
import { ManglePanel } from '@/components/config/ManglePanel'
import { AddressListPanel } from '@/components/config/AddressListPanel'
import { ConnTrackPanel } from '@/components/config/ConnTrackPanel'
import { PppPanel } from '@/components/config/PppPanel'
import { IpsecPanel } from '@/components/config/IpsecPanel'
import { NetworkToolsPanel } from '@/components/config/NetworkToolsPanel'
import { BridgePortPanel } from '@/components/config/BridgePortPanel'
import { BridgeVlanPanel } from '@/components/config/BridgeVlanPanel'
import { SnmpPanel } from '@/components/config/SnmpPanel'
import { ClientsTab } from '@/components/network/ClientsTab'
import { VpnTab } from '@/components/network/VpnTab'
import { LogsTab } from '@/components/network/LogsTab'
import { WirelessStationTable } from '@/components/wireless/WirelessStationTable'
import { RFStatsCard } from '@/components/wireless/RFStatsCard'

interface DeviceBodyProps {
  tenantId: string
  deviceId: string
  device: DeviceResponse
  activeTab: string
  onTabChange: (tab: string) => void
  /** The subject open inside Configure, or null for its front page. */
  section: string | null
  onSectionChange: (section: string | null) => void
  /** Whether to offer Configure at all. */
  configurable: boolean
  /** Render slot for the overview tab content (passed from device detail page) */
  overviewContent: React.ReactNode
  /** Render slot for the alerts tab content */
  alertsContent: React.ReactNode
}

export function DeviceBody({
  tenantId,
  deviceId,
  device,
  activeTab,
  onTabChange,
  section,
  onSectionChange,
  configurable,
  overviewContent,
  alertsContent,
}: DeviceBodyProps) {
  const router = (device.device_type ?? 'routeros') === 'routeros'
  const configuring = activeTab === 'configure'
  const shown = configuring ? section : activeTab
  const content = (
    <div className="min-w-0" key={shown}>
      {shown === 'details' && <div className="grid gap-3 items-start xl:grid-cols-2 [overflow-wrap:anywhere]">{overviewContent}</div>}
      {shown === 'overview' && (
        <div className="space-y-4">
          <HealthTab tenantId={tenantId} deviceId={deviceId} active />
          <section className="min-w-0 rounded-lg border border-border bg-panel p-4">
            <h2 className="mb-3">Interfaces now</h2>
            <InterfaceGauges tenantId={tenantId} deviceId={deviceId} active />
          </section>
          {(device.device_type ?? 'routeros') === 'routeros' && (
            <ConfigHistorySection tenantId={tenantId} deviceId={deviceId} deviceName={device.hostname} />
          )}
        </div>
      )}
      {shown === 'health' && (
        <HealthTab tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'traffic' && (
        <InterfacesTab tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'wireless' && (
        <WirelessTab tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'stations' && (
        <div className="space-y-4">
          <WirelessStationTable tenantId={tenantId} deviceId={deviceId} active />
          <RFStatsCard tenantId={tenantId} deviceId={deviceId} active />
        </div>
      )}
      {shown === 'interfaces' && (
        <InterfacesPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'ports' && (
        <SwitchPortManager tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'firewall' && (
        <FirewallPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'dhcp' && (
        <DhcpPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'dhcp-client' && (
        <DhcpClientPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'dns' && (
        <DnsPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'wifi' && (
        <WifiPanel tenantId={tenantId} deviceId={deviceId} active routerosVersion={device.routeros_version} />
      )}
      {shown === 'queues' && (
        <QueuesPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'routes' && (
        <RoutesPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'addresses' && (
        <AddressPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'arp' && (
        <ArpPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'pools' && (
        <PoolPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'system' && (
        <SystemPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'users' && (
        <UsersPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'services' && (
        <ServicesPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'scripts' && (
        <ScriptsPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'mangle' && (
        <ManglePanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'addr-lists' && (
        <AddressListPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'conntrack' && (
        <ConnTrackPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'ppp' && (
        <PppPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'ipsec' && (
        <IpsecPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'net-tools' && (
        <NetworkToolsPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'bridge-ports' && (
        <BridgePortPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'bridge-vlans' && (
        <BridgeVlanPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'snmp' && (
        <SnmpPanel tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'clients' && (
        <ClientsTab tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'vpn' && (
        <VpnTab tenantId={tenantId} deviceId={deviceId} active />
      )}
      {shown === 'logs' && (
        <LogsTab tenantId={tenantId} deviceId={deviceId} active routerLog={router} />
      )}
      {shown === 'config' && (
        <ConfigTab
          tenantId={tenantId}
          deviceId={deviceId}
          deviceHostname={device.hostname}
          active
        />
      )}
      {shown === 'alerts' && alertsContent}
      {shown === 'setup-internet' && <InternetSetupPanel tenantId={tenantId} deviceId={deviceId} active />}
      {shown === 'setup-lan' && <LanDhcpPanel tenantId={tenantId} deviceId={deviceId} active />}
      {shown === 'setup-wifi' && <WifiSimplePanel tenantId={tenantId} deviceId={deviceId} active routerosVersion={device.routeros_version} />}
      {shown === 'setup-ports' && <PortForwardingPanel tenantId={tenantId} deviceId={deviceId} active />}
      {shown === 'setup-firewall' && <FirewallBasicsPanel tenantId={tenantId} deviceId={deviceId} active />}
      {shown === 'setup-dns' && <DnsSimplePanel tenantId={tenantId} deviceId={deviceId} active />}
      {shown === 'setup-system' && <SystemSimplePanel tenantId={tenantId} deviceId={deviceId} active />}
    </div>
  )
  return (
    <>
      <DeviceTabs sections={deviceTabs(router, configurable)} active={activeTab} onChange={onTabChange} />
      {configuring ? <Configure section={section} onSection={onSectionChange}>{content}</Configure> : content}
    </>
  )
}
