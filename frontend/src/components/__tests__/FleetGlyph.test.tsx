import { expect, it } from 'vitest'
import { render } from '@/test/test-utils'
import { Glyph } from '@/components/fleet/WorkspaceParts'
import type { FleetDevice } from '@/lib/api'

it.each([
  ['UDM-Pro', 'router'],
  ['UniFi Dream Router', 'router'],
  ['Cloud Gateway Ultra', 'router'],
  ['USW-Pro', 'network'],
  ['UniFi Switch Lite', 'network'],
  ['UniFi AP', 'wifi'],
  ['Switchboard AP', 'wifi'],
  ['GatewayEast AP', 'wifi'],
])('classifies UniFi model %s', (model, icon) => {
  const device = { model, unifi_linked: true } as FleetDevice
  const { container } = render(<Glyph d={device} />)
  expect(container.querySelector('svg')).toHaveClass('lucide-' + icon)
})
