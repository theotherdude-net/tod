export interface Section { id: string; label: string }
export interface SidebarGroup { label: string; items: Section[] }

// Sections of a device TOD only monitors. Logs is here for the events TOD stores, which any
// device can send.
const MONITOR: Section[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'health', label: 'Health' },
  { id: 'traffic', label: 'Traffic' },
  { id: 'alerts', label: 'Alerts' },
  { id: 'details', label: 'Details' },
]
const RADIOS: Section[] = [
  { id: 'wireless', label: 'Wireless' },
  { id: 'stations', label: 'Stations' },
]
const LOGS: Section = { id: 'logs', label: 'Logs' }
export const monitorTabs = [...MONITOR, LOGS].map((s) => s.id)
export const radioTabs = RADIOS.map((s) => s.id)

/** The tabs of the device page: what watches the device, then one Configure entry. */
export function deviceTabs(radios: boolean, configurable: boolean): Section[] {
  return [...MONITOR, ...(radios ? RADIOS : []), LOGS, ...(configurable ? [{ id: 'configure', label: 'Configure' }] : [])]
}

/** One subject of a router's configuration. `also` holds other words people look for it by. */
export interface Subject extends Section { says: string; also?: string }

/** The jobs most people come for. Each asks only for what the job needs. */
export const JOBS: Subject[] = [
  { id: 'setup-internet', label: 'Connect to the internet', says: 'DHCP, PPPoE or a fixed address from your provider', also: 'wan pppoe isp' },
  { id: 'setup-lan', label: 'Set up the local network', says: 'The router’s own address and the addresses it hands out', also: 'lan dhcp' },
  { id: 'setup-wifi', label: 'Set up WiFi', says: 'Network name, password and channel', also: 'ssid wireless' },
  { id: 'setup-ports', label: 'Forward a port', says: 'Let the outside reach something inside', also: 'nat dst-nat open port' },
  { id: 'setup-firewall', label: 'Turn on basic protection', says: 'A safe set of firewall rules, and addresses to block or allow', also: 'security block' },
  { id: 'setup-dns', label: 'Choose name servers', says: 'Where the router looks up names, and names of your own', also: 'dns resolver' },
  { id: 'setup-system', label: 'Name, time and restart', says: 'What the router is called, its clock and restarting it', also: 'identity ntp reboot' },
]

export interface SubjectGroup { label: string; items: Subject[] }
/** Everything else on the router, by subject. Each ID was once an address of its own and must still open. */
export const SUBJECTS: SubjectGroup[] = [
  { label: 'Ports and interfaces', items: [
    { id: 'interfaces', label: 'Interfaces', says: 'Every port, bridge, VLAN and tunnel on the router' },
    { id: 'ports', label: 'Switch ports', says: 'What each physical port does and which network it is in' },
    { id: 'bridge-ports', label: 'Bridge ports', says: 'Which ports belong to which bridge' },
    { id: 'bridge-vlans', label: 'Bridge VLANs', says: 'Tagged and untagged networks on each bridge', also: 'vlan tag' },
  ] },
  { label: 'Addresses and routes', items: [
    { id: 'addresses', label: 'IP addresses', says: 'The addresses the router has on each interface' },
    { id: 'routes', label: 'Routes', says: 'Where the router sends traffic, and its default gateway', also: 'gateway' },
    { id: 'dhcp', label: 'DHCP server', says: 'Addresses handed out, leases and reservations', also: 'lease' },
    { id: 'dhcp-client', label: 'DHCP client', says: 'Addresses the router gets from another network' },
    { id: 'pools', label: 'Address pools', says: 'Ranges that DHCP and VPN take addresses from' },
    { id: 'dns', label: 'DNS', says: 'Name servers, static names and the cache' },
    { id: 'arp', label: 'ARP', says: 'Which hardware address holds which IP address', also: 'mac' },
  ] },
  { label: 'Firewall', items: [
    { id: 'firewall', label: 'Filter and NAT rules', says: 'What is let through, what is dropped, and translated addresses', also: 'masquerade dst-nat' },
    { id: 'mangle', label: 'Mangle', says: 'Marks on packets and connections, for routing and queues', also: 'mark' },
    { id: 'addr-lists', label: 'Address lists', says: 'Named lists of addresses for rules to use' },
    { id: 'conntrack', label: 'Active connections', says: 'Connections the router is following right now', also: 'connection tracking conntrack' },
  ] },
  { label: 'WiFi and speed limits', items: [
    { id: 'wifi', label: 'WiFi', says: 'Radios, networks and security profiles', also: 'ssid wireless' },
    { id: 'queues', label: 'Queues', says: 'Speed limits for customers, addresses and interfaces', also: 'bandwidth limit shaping qos' },
  ] },
  { label: 'VPN', items: [
    { id: 'vpn', label: 'Tunnels', says: 'The VPN tunnels on this router and whether they are up', also: 'wireguard l2tp' },
    { id: 'ppp', label: 'PPP', says: 'Profiles, users and sessions of PPPoE, L2TP and the like', also: 'pppoe secret' },
    { id: 'ipsec', label: 'IPsec', says: 'Peers, policies and what is connected' },
  ] },
  { label: 'The router itself', items: [
    { id: 'system', label: 'System', says: 'Name, clock, hardware and restarting', also: 'identity reboot ntp' },
    { id: 'users', label: 'Router logins', says: 'Who can sign in to the router itself', also: 'user password' },
    { id: 'services', label: 'Services', says: 'API, SSH, WinBox and web access, and who may use them', also: 'api ssh www winbox' },
    { id: 'snmp', label: 'SNMP', says: 'Whether the router answers SNMP, and to whom', also: 'community' },
    { id: 'scripts', label: 'Scripts and schedules', says: 'What the router runs by itself', also: 'scheduler' },
  ] },
  { label: 'Tools and backups', items: [
    { id: 'net-tools', label: 'Ping, traceroute and torch', says: 'Test the network from the router’s side', also: 'bandwidth test' },
    { id: 'clients', label: 'Connected clients', says: 'Everything the router sees on its networks' },
    { id: 'config', label: 'Backups and restore', says: 'Saved configurations, what changed between them, and going back', also: 'restore export' },
  ] },
]
export const ALL_SUBJECTS = [...JOBS, ...SUBJECTS.flatMap((group) => group.items)]
export const CONFIGURE_SECTIONS = ALL_SUBJECTS.map((s) => s.id)
/** Sections that had an address of their own before Configure was one entry. */
export const FORMER_ADDRESSES = SUBJECTS.flatMap((group) => group.items.map((s) => s.id))
