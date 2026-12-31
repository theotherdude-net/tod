const V4 = /^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$/
const V6 = /^(?=.*:.*:)[0-9a-f:]{2,39}$/i

function valid(address: string, port: number) {
  const unspecified = /^[0.]+$|^[0:]+$/.test(address)
  return (V4.test(address) || V6.test(address)) && !unspecified && Number.isInteger(port) && port >= 1 && port <= 65535
}

/** RouterOS 7 commands that send logs and traps to one address. Null for anything but one address. */
export function routerCommands(address: string, port: number): string[] | null {
  if (!valid(address, port)) return null
  return [
    `/system logging action add name=tod target=remote remote=${address} remote-port=${port} remote-protocol=udp remote-log-format=syslog syslog-time-format=iso8601`,
    ...['info', 'warning', 'error', 'critical'].map((t) => `/system logging add action=tod topics=${t}`),
    `/snmp set enabled=yes trap-target=${address} trap-version=2 trap-generators=interfaces,start-trap`,
  ]
}

/**
 * RouterOS 7 commands that export IPFIX to one address. A one-minute active timeout makes a long
 * flow report every minute. The RouterOS default is 30 minutes.
 */
export function flowCommands(address: string, port: number): string[] | null {
  if (!valid(address, port)) return null
  return [
    '/ip traffic-flow set enabled=yes interfaces=all active-flow-timeout=1m inactive-flow-timeout=15s',
    `/ip traffic-flow target add dst-address=${address} port=${port} version=ipfix v9-template-refresh=20 v9-template-timeout=1m`,
  ]
}
