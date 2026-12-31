import { expect, it } from 'vitest'
import { pageTitle } from '../usePageTitle'

it.each([
  ['/', '', 'Overview'],
  ['/', '?classic=true', 'Overview'],
  ['/topology', '', 'Topology'],
  ['/config-editor', '', 'Configuration'],
  ['/integrations', '', 'Connected services'],
  ['/tenants/org/users', '', 'Users & access'],
  ['/topology', '?map=true', 'Topology map'],
  ['/devices', '?device=123', 'Devices'],
  ['/tenants/org/devices/', '', 'Inventory'],
  ['/tenants/org/devices/scan', '', 'Scan subnet'],
  ['/tenants/org/devices/123', '', 'Device details'],
])('names the screen at %s%s', (path, search, title) => {
  expect(pageTitle(path, search)).toBe(title)
})
