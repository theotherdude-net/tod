import { expect, it } from 'vitest'
import { deviceKind } from './topologyKind'

// One line per product family in the table.
it.each([
  ['MikroTik Cloud Core Router', 'router', ['CCR2004-16G-2S+', 'RouterOS CCR1036-8G-2S+']],
  ['MikroTik Cloud Hosted Router', 'router', ['CHR', 'CHR QEMU Standard PC']],
  ['MikroTik hEX and L009', 'router', ['hEX S', 'L009UiGS']],
  ['MikroTik RouterBOARD routers', 'router', ['RB4011iGS+', 'RB5009UG+S+', 'RB750Gr3', 'RB2011UiAS', 'RB1100AHx4']],
  ['UniFi gateways', 'router', ['UDM Pro', 'UDR7', 'UCG Ultra', 'UXG Lite', 'USG-3P', 'Dream Router 7', 'UniFi Dream Machine']],
  ['MikroTik switches', 'switch', ['CRS326-24G-2S+', 'CSS610-8G-2S+', 'RouterOS CRS112-8P-4S']],
  ['UniFi switches', 'switch', ['USW-24', 'USW Flex Mini', 'US-8-60W']],
  ['MikroTik access points', 'access point', ['cAP ac', 'cAPGi-5acD2nD', 'wAP R', 'hAP ax^2', 'mAP lite']],
  ['UniFi access points', 'access point', ['U6 Pro', 'U7 Lite', 'UAP-AC-Pro']],
  ['Proxmox nodes and guests', 'server', ['Proxmox Node · node/pve1', 'Proxmox Virtual machine · qemu/100', 'Proxmox Container · lxc/101']],
])('%s: %s', (_, kind, models) => {
  for (const model of models) expect([model, deviceKind(model)]).toEqual([model, kind])
})

it('leaves a model it does not know as unknown', () => {
  for (const model of [null, '', '  ', 'SXT 5 ac', 'RB911G-5HPacD', 'Example UPS 1500', 'Proxmox Storage · local', 'USP-PDU-Pro', 'Capsule 9', 'USWX'])
    expect([model, deviceKind(model)]).toEqual([model, 'unknown'])
})

it('does not read a kind from words in free text', () => {
  for (const model of [
    'Example L3 Switch, version 2.1', 'Example router software', 'UPS for switch room', 'KVM switch 4-port', 'Access point controller',
    'Linux switch-1 5.15.0-91-generic x86_64', 'Linux CCR2004 6.1.0', 'Backup of RB4011', 'Rack CRS326', 'router',
  ]) expect([model, deviceKind(model)]).toEqual([model, 'unknown'])
})
