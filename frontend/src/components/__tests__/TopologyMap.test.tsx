import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { networkApi, type TopologyNode } from '@/lib/networkApi'
import { TopologyMap } from '@/components/network/TopologyMap'

vi.mock('@tanstack/react-router', () => ({ useNavigate: () => vi.fn() }))

const node = (i: number, extra: Partial<TopologyNode> = {}): TopologyNode => ({
  id: `d${i}`, hostname: `Site ${i}`, ip: `192.0.2.${i}`, status: 'online', model: 'CCR2004-16G-2S+', uptime: null, ...extra,
})
const many = (count: number) => Array.from({ length: count }, (_, i) => node(i))

const show = async (nodes: TopologyNode[], over = {}) => {
  const graph = {
    nodes,
    edges: nodes.slice(1).map((n) => ({ source: nodes[0].id, target: n.id, label: 'ether1' })),
    ranges: [],
    unread: 0,
    ...over,
  }
  vi.spyOn(networkApi, 'getTopology').mockResolvedValue(graph)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const map = (selectedId?: string, fleet?: ReadonlyMap<string, string>) => (
    <QueryClientProvider client={client}>
      <TopologyMap tenantId="org-1" selectedId={selectedId} fleet={fleet} />
    </QueryClientProvider>
  )
  const view = render(map())
  await screen.findByTestId('topology-map')
  return {
    ...view,
    update: (selectedId?: string, fleet?: ReadonlyMap<string, string>) => view.rerender(map(selectedId, fleet)),
    refresh: (nodes: TopologyNode[]) => client.setQueryData(['topology', 'org-1'], { ...graph, nodes }),
  }
}

let wide = true
beforeEach(() => {
  wide = true
  vi.stubGlobal('matchMedia', () => ({ matches: !wide, addEventListener: () => {}, removeEventListener: () => {} }))
  vi.stubGlobal('ResizeObserver', class {
    callback: ResizeObserverCallback
    constructor(callback: ResizeObserverCallback) { this.callback = callback }
    observe(target: Element) { this.callback([{ target } as ResizeObserverEntry], this as unknown as ResizeObserver) }
    unobserve() {}
    disconnect() {}
  })
  vi.stubGlobal('DOMMatrixReadOnly', class { m22 = 1 })
  // jsdom has no SVG layout. React Flow measures edge labels with it.
  Object.defineProperty(SVGElement.prototype, 'getBBox', { configurable: true, value: () => ({ x: 0, y: 0, width: 40, height: 14 }) })
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(200)
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(88)
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  Reflect.deleteProperty(SVGElement.prototype, 'getBBox')
})

it.each([[24, 0], [25, 1]])('with %i devices shows %i minimaps', async (count, maps) => {
  const { container } = await show(many(count))
  expect(container.querySelectorAll('.react-flow__minimap')).toHaveLength(maps)
})

it('shows no minimap on a phone', async () => {
  wide = false
  const { container } = await show(many(30))
  expect(container.querySelector('.react-flow__minimap')).toBeNull()
})

it('says the kind, the name and the status of each device', async () => {
  await show([
    node(0),
    node(1, { model: 'CRS326-24G-2S+', status: 'offline' }),
    node(2, { model: 'cAP ac' }),
    node(3, { model: 'Proxmox Node · node/pve1' }),
    node(4, { model: null, hostname: 'switch-in-name' }),
  ])
  for (const [id, kind, name, status] of [
    ['d0', 'Router', 'Site 0', 'Online'],
    ['d1', 'Switch', 'Site 1', 'Offline'],
    ['d2', 'Access point', 'Site 2', 'Online'],
    ['d3', 'Server', 'Site 3', 'Online'],
    ['d4', 'Unknown kind', 'switch-in-name', 'Online'],
  ]) {
    const device = screen.getByTestId(`rf__node-${id}`)
    expect(within(device).getByRole('img', { name: kind })).toBeInTheDocument()
    expect(device).toHaveTextContent(name)
    expect(device).toHaveTextContent(status)
  }
})

it('draws a different icon for each kind', async () => {
  await show([node(0), node(1, { model: 'CRS326' }), node(2, { model: 'cAP ac' }), node(3, { model: 'Proxmox Node · a' }), node(4, { model: null })])
  const icons = [0, 1, 2, 3, 4].map((i) => within(screen.getByTestId(`rf__node-d${i}`)).getByRole('img').innerHTML)
  expect(new Set(icons).size).toBe(5)
})

it('marks trouble with a dashed border as well as a color', async () => {
  await show([node(0), node(1, { status: 'offline' }), node(2, { status: 'degraded' }), node(3, { status: 'unknown' })])
  const dashed = [0, 1, 2, 3].map((i) => !!screen.getByTestId(`rf__node-d${i}`).querySelector('.border-dashed'))
  expect(dashed).toEqual([false, true, true, true])
})

it('shields the name and the status separately from lines behind the device', async () => {
  await show([node(0), node(1, { status: 'offline' })])
  for (const i of [0, 1]) {
    const device = screen.getByTestId(`rf__node-d${i}`)
    const name = within(device).getByText(`Site ${i}`)
    expect(name).toHaveClass('bg-panel')
    expect(name.nextElementSibling).toHaveClass('bg-panel')
    // A hidden status must leave the links visible in the space it still occupies.
    expect(name.parentElement).not.toHaveClass('bg-panel')
  }
})

it('says so when some names do not fit, and only then', async () => {
  const { container } = await show(many(30))
  expect(screen.queryByText('Some names hidden at this zoom')).toBeNull()
  const out = container.querySelector('.react-flow__controls-zoomout')!
  for (let i = 0; i < 6; i++) fireEvent.click(out)
  expect(await screen.findByText('Some names hidden at this zoom')).toBeInTheDocument()
  // A hidden name is still there for a screen reader.
  expect(screen.getByTestId('rf__node-d29')).toHaveTextContent('Site 29')
})

it('updates the same device when its name, kind and status change', async () => {
  const { container, refresh } = await show(many(2))
  const device = screen.getByTestId('rf__node-d1')
  expect(device).toHaveTextContent('Site 1')
  refresh([node(0), node(1, { hostname: 'Hill', model: 'CRS326-24G-2S+', status: 'offline' })])
  await waitFor(() => expect(device).toHaveTextContent('Hill'))
  expect(device).toHaveTextContent('Offline')
  expect(within(device).getByRole('img', { name: 'Switch' })).toBeInTheDocument()
  fireEvent.click(device)
  expect(await screen.findByText('Kind: Switch')).toBeInTheDocument()
  fireEvent.click(container.querySelector('.react-flow__pane')!)
  expect(screen.queryByText('Kind: Switch')).toBeNull()
})

it('reveals a hidden name on selection or an offline update without losing the status text', async () => {
  const nodes = many(30)
  const { container, update } = await show(nodes)
  const out = container.querySelector('.react-flow__controls-zoomout')!
  for (let i = 0; i < 6; i++) fireEvent.click(out)
  await screen.findByText('Some names hidden at this zoom')
  const label = (id: string) => screen.getByTestId(`rf__node-${id}`).querySelector('strong')!.parentElement!
  // React Flow applies the new node data after the legend updates.
  const hidden = await waitFor(() => {
    const device = nodes.find((n) => label(n.id).classList.contains('opacity-0'))
    if (!device) throw new Error('Expected a hidden device label')
    return device
  })
  expect(label(hidden.id)).toHaveTextContent('Online')
  update(hidden.id)
  await waitFor(() => expect(label(hidden.id)).not.toHaveClass('opacity-0'))
  const icon = within(screen.getByTestId(`rf__node-${hidden.id}`)).getByRole('img').parentElement!
  expect(icon).toHaveClass('ring-2')
  update()
  await waitFor(() => expect(label(hidden.id)).toHaveClass('opacity-0'))
  expect(icon).not.toHaveClass('ring-2')
  update(undefined, new Map(nodes.map((n) => [n.id, n === hidden ? 'offline' : 'online'])))
  await waitFor(() => expect(label(hidden.id)).toHaveTextContent('Offline'))
  expect(label(hidden.id)).not.toHaveClass('opacity-0')
})

it('lets Space press buttons on and outside the map', async () => {
  const user = userEvent.setup()
  const { unmount } = await show(many(3))
  const hide = screen.getByRole('button', { name: 'Hide link labels' })
  hide.focus()
  await user.keyboard('[Space]')
  expect(screen.getByRole('button', { name: 'Show link labels' })).toHaveFocus()
  await user.keyboard('[Enter]')
  expect(hide).toHaveTextContent('Hide link labels')

  const click = vi.fn()
  const { getByText } = render(<button onClick={click}>Switch maps</button>)
  const other = getByText('Switch maps')
  other.focus()
  await user.keyboard('[Space]')
  expect(click).toHaveBeenCalledTimes(1)

  const listener = vi.fn()
  document.addEventListener('keydown', listener)
  try {
    unmount()
    await user.keyboard('[Space]')
    expect(click).toHaveBeenCalledTimes(2)
    expect(listener).toHaveBeenCalledTimes(1)
  } finally {
    document.removeEventListener('keydown', listener)
  }
})

it('passes Space through for the canvas and releases pan after focus moves', async () => {
  await show(many(3))
  const space = { key: ' ', code: 'Space' }
  const button = screen.getByRole('button', { name: 'Hide link labels' })
  // React Flow cancels Space when panning. It must still receive the key release.
  expect(fireEvent.keyDown(document.body, space)).toBe(false)
  button.focus()
  const release = vi.fn()
  document.addEventListener('keyup', release)
  try {
    fireEvent.keyUp(button, space)
    expect(release).toHaveBeenCalledOnce()
  } finally {
    document.removeEventListener('keyup', release)
  }
})

it('keeps every device reachable by keyboard', async () => {
  await show(many(3))
  for (const i of [0, 1, 2]) {
    const device = screen.getByTestId(`rf__node-d${i}`)
    expect(device).toHaveAttribute('tabindex', '0')
    expect(device).toHaveAttribute('role', 'button')
  }
})

it('names the kind in the details of a selected device', async () => {
  await show([node(0, { model: 'cAP ac' })])
  fireEvent.click(screen.getByTestId('rf__node-d0'))
  await waitFor(() => expect(screen.getByText('Kind: Access point')).toBeInTheDocument())
})

it('heads devices with no known link by the range they share, and draws no line for it', async () => {
  const nodes = many(20)
  const { container } = await show(nodes, { edges: [], ranges: [{ network: '192.0.2.0/24', devices: nodes.map((n) => n.id) }] })
  const heading = screen.getByText('192.0.2.0/24')
  expect(heading).toHaveTextContent('192.0.2.0/24 20 devices')
  expect(container.querySelectorAll('.react-flow__edge')).toHaveLength(0)
  // It is not a device: pressing it opens nothing.
  fireEvent.click(heading)
  expect(screen.queryByText(/^Kind:/)).toBeNull()
})

it('says when routers did not answer, and only then', async () => {
  const { unmount } = await show(many(2), { unread: 3 })
  expect(screen.getByText('3 routers did not answer, so links may be missing')).toBeInTheDocument()
  unmount()
  await show(many(2))
  expect(screen.queryByText(/did not answer/)).toBeNull()
})
