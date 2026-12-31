/**
 * TopologyMap -- Reactflow-based network topology visualization.
 *
 * Renders managed devices as custom nodes with an icon for their kind, hostname
 * and status. Edges are discovered neighbors, recorded paths and tunnels. See
 * topologyLayout.ts for where each device stands.
 *
 * Double-click a node to navigate to its device detail page.
 */

import { createContext, memo, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { DeviceStatus } from '@/components/ui/device-status'
import { useNavigate } from '@tanstack/react-router'
import ReactFlow, {
  Controls,
  MiniMap,
  type Node,
  type Edge,
  type NodeProps,
  type NodeChange,
  Handle,
  Position,
  MarkerType,
  useStore,
} from 'reactflow'
import { Loader2, NetworkIcon } from 'lucide-react'
import { cn, counted } from '@/lib/utils'
import { networkApi, type TopologyNode, type TopologyEdge } from '@/lib/networkApi'
import { deviceKind, kinds, type DeviceKind } from './topologyKind'
import { layoutMap } from './topologyLayout'
import { labelScale, placeLabels, type Label, type Shown } from './topologyLabels'
import 'reactflow/dist/style.css'

// ---------------------------------------------------------------------------
// Sizes
// ---------------------------------------------------------------------------

const NODE_WIDTH = 200
// Icon, gap, one hostname line and the status line. Longer names wrap.
const NODE_HEIGHT = 48 + 4 + 20 + 16
const PHONE_WIDTH = 112
/** Below this many devices the whole map is easy to take in without an overview. */
const MINIMAP_DEVICES = 25
/** From this many devices, wider columns give the enlarged names room side by side. */
const WIDE_COLUMNS = 12

// ---------------------------------------------------------------------------
// Custom DeviceNode component
// ---------------------------------------------------------------------------

interface DeviceNodeData {
  focused?: boolean
  vertical: boolean
  kind: DeviceKind
  /** How much of the label fits at this zoom. Nothing means the name shows on hover or focus. */
  shown?: Shown
  hostname: string
  ip: string
  status: string
  model: string | null
  uptime: string | null
}

// Only the labels need the scale. Inheriting it from the map restyles every node and edge.
const LabelScale = createContext(1)

function DeviceLabel({ className, children }: { className: string; children: React.ReactNode }) {
  const scale = useContext(LabelScale)
  return <div style={{ transform: `scale(${scale})` }} className={className}>{children}</div>
}

const DeviceNode = memo(function DeviceNode(data: DeviceNodeData) {
  const [kindName, DeviceIcon] = kinds[data.kind]
  const online = data.status === 'online'
  const state = online ? 'text-success' : data.status === 'offline' ? 'text-error' : data.status === 'degraded' || data.status === 'stale' ? 'text-warning' : 'text-unknown'
  const reveal = 'group-hover:opacity-100 group-focus-visible:opacity-100'
  return (
    <div className={cn('flex flex-col items-center', data.vertical ? 'w-[112px]' : 'w-[200px]')}>
      <Handle type="target" position={data.vertical ? Position.Top : Position.Left}
        className={data.vertical ? '!opacity-0' : '!opacity-0 !top-6 !left-[76px]'} />
      <div className={cn('grid place-items-center rounded-inset border-2 bg-panel h-12 w-12', state, !online && 'border-dashed',
        'group-focus-visible:ring-2 group-focus-visible:ring-accent group-focus-visible:ring-offset-2 group-focus-visible:ring-offset-panel',
        data.focused && 'ring-2 ring-accent ring-offset-2 ring-offset-panel')}>
        <DeviceIcon size={26} role="img" aria-hidden={false} aria-label={kindName} />
      </div>
      {/* Hidden text keeps its place, so zooming never moves a device. Screen readers always read it. */}
      <DeviceLabel className={cn('mt-1 flex max-w-full flex-col items-center origin-top', !data.shown && 'opacity-0', reveal)}>
        <strong className="max-w-full bg-panel text-center text-sm leading-5 [overflow-wrap:anywhere]">{data.hostname}</strong>
        <span className={cn('flex h-4 items-center bg-panel', data.shown === 'name' && 'opacity-0', reveal)}><DeviceStatus status={data.status} /></span>
      </DeviceLabel>
      <Handle type="source" position={data.vertical ? Position.Bottom : Position.Right}
        className={data.vertical ? '!opacity-0' : '!opacity-0 !top-6 !right-[76px]'} />
    </div>
  )
})

function MapControls() {
  useEffect(() => {
    // React Flow binds Space to pan on document, even on buttons outside the map.
    // Leave keyup alone so a pan ends if focus moves to a button mid-gesture.
    function keepButtonSpace(event: KeyboardEvent) {
      if (event.key !== ' ' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
      if (event.target instanceof HTMLButtonElement && event.target === document.activeElement) {
        event.stopPropagation()
      }
    }

    document.body.addEventListener('keydown', keepButtonSpace)
    return () => document.body.removeEventListener('keydown', keepButtonSpace)
  }, [])

  return (
    <Controls position="bottom-right" showInteractive={false}
      className="!bg-panel !border-border [&_svg]:fill-current [&>button]:!bg-panel [&>button]:!border-border [&>button]:!text-text-secondary [&>button:hover]:!bg-elevated"
    />
  )
}

/** Reports the label size for the current zoom. It must sit inside ReactFlow. */
function LabelZoom({ onChange }: { onChange: (scale: number) => void }) {
  const scale = useStore((s) => labelScale(s.transform[2]))
  useEffect(() => onChange(scale), [scale, onChange])
  return null
}

/** Says why the devices below it stand together. Sharing a range is not a link. */
function RangeNode({ data }: NodeProps<{ network: string | null; count: number }>) {
  const scale = useContext(LabelScale)
  return (
    <p className="origin-bottom-left whitespace-nowrap text-sm text-text-secondary" style={{ transform: `scale(${scale})` }}>
      {data.network ?? 'No known link'} <span className="text-text-muted">{counted(data.count, 'device', 'devices')}</span>
    </p>
  )
}

// Zooming can change a few labels while leaving the other devices unchanged.
const nodeTypes = {
  device: ({ data }: NodeProps<DeviceNodeData>) => <DeviceNode {...data} />,
  range: RangeNode,
}

// ---------------------------------------------------------------------------
// Tooltip (shown on single click / hover)
// ---------------------------------------------------------------------------

interface TooltipData {
  id: string
  hostname: string
  ip: string
  kind: DeviceKind
  model: string | null
  status: string
  uptime: string | null
}

function NodeTooltip({ data, open, close }: { data: TooltipData; open: () => void; close: () => void }) {
  return (
    <div
      className="absolute z-50 rounded-lg border border-border bg-elevated px-3 py-2 text-xs right-3 bottom-12 max-w-[90%] [overflow-wrap:anywhere]"
    >
      <button className="text-accent underline py-2" onClick={open}>Open {data.hostname}</button>
      <button className="ml-3 p-2" onClick={close}>Close</button>
      <div className="text-text-muted mt-0.5">IP: {data.ip}</div>
      <div className="text-text-muted">Kind: {kinds[data.kind][0]}</div>
      {data.model && <div className="text-text-muted">Model: {data.model}</div>}
      <div className="text-text-muted">
        Status:{' '}
        <DeviceStatus status={data.status} />
      </div>
      {data.uptime && <div className="text-text-muted">Uptime: {data.uptime}</div>}
    </div>
  )
}

// ---------------------------------------------------------------------------
// TopologyMap component
// ---------------------------------------------------------------------------

interface TopologyMapProps {
  fleet?: ReadonlyMap<string, string>
  selectedId?: string
  onSelect?: (id: string) => void
  tenantId: string
}

export function TopologyMap({ tenantId, selectedId, onSelect, fleet }: TopologyMapProps) {
  const navigate = useNavigate()
  const [vertical, setVertical] = useState(() => window.matchMedia('(max-width: 660px)').matches)
  useEffect(() => {
    const media = window.matchMedia('(max-width: 660px)')
    const update = () => setVertical(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])
  const [tooltip, setTooltip] = useState<TooltipData | null>(null)
  const [labels, setLabels] = useState(true)

  const { data: graph, isLoading, error } = useQuery({
    queryKey: ['topology', tenantId],
    queryFn: () => networkApi.getTopology(tenantId),
    enabled: !!tenantId,
    refetchInterval: 5 * 60 * 1000, // Re-fetch every 5 minutes (matches cache TTL)
  })

  // Only show devices from this workspace, even when the cached graph is older.
  const topology = useMemo(() => {
    if (!graph || !fleet) return graph
    return {
      ...graph,
      nodes: graph.nodes.filter((n) => fleet.has(n.id)),
      edges: graph.edges.filter((e) => fleet.has(e.source) && fleet.has(e.target)),
      ranges: graph.ranges.map((r) => ({ ...r, devices: r.devices.filter((id) => fleet.has(id)) })).filter((r) => r.devices.length > 1),
    }
  }, [graph, fleet])

  // React Flow measures wrapped labels after layout, including font and width changes.
  const [heights, setHeights] = useState(new Map<string, number>())
  const onNodesChange = useCallback((changes: NodeChange[]) => {
    const measured = changes.filter((change) => change.type === 'dimensions')
    if (!measured.length) return
    setHeights((previous) => {
      let next = previous
      for (const { id, dimensions } of measured) {
        if (!dimensions || dimensions.height === (previous.get(id) ?? NODE_HEIGHT)) continue
        if (next === previous) next = new Map(previous)
        if (dimensions.height === NODE_HEIGHT) next.delete(id)
        else next.set(id, dimensions.height)
      }
      return next
    })
  }, [])

  // Convert backend data to reactflow nodes/edges
  const { nodes, edges } = useMemo(() => {
    if (!topology?.nodes.length) return { nodes: [], edges: [] }

    const rfNodes: Node<DeviceNodeData>[] = topology.nodes.map((n: TopologyNode) => ({
      id: n.id,
      type: 'device',
      data: {
        vertical,
        kind: deviceKind(n.model),
        hostname: n.hostname,
        ip: n.ip,
        status: fleet?.get(n.id) ?? n.status,
        model: n.model,
        uptime: n.uptime,
      },
      position: { x: 0, y: 0 }, // Will be set by dagre
    }))

    const rfEdges: Edge[] = topology.edges.map((e: TopologyEdge) => {
      const isVpn = e.label === 'WireGuard route'
      return {
        id: `${e.source}-${e.target}-${e.label}`,
        source: e.source,
        target: e.target,
        label: e.label,
        style: { stroke: isVpn ? 'hsl(var(--accent))' : 'hsl(var(--map-link))', strokeWidth: 3 },
        labelStyle: { fill: 'hsl(var(--text-muted))' },
        labelBgStyle: { fill: 'hsl(var(--map-paper))', fillOpacity: 0.9 },
        labelBgPadding: [4, 2] as [number, number],
        markerEnd: { type: MarkerType.ArrowClosed, width: 12, height: 12 },
      }
    })
    const cell = { width: (vertical ? PHONE_WIDTH : NODE_WIDTH) + 12, height: Math.max(NODE_HEIGHT, ...heights.values()) + 30 }
    const { places, headings } = layoutMap(rfNodes.map((n) => n.id), rfEdges, topology.ranges, {
      cell, vertical, ranksep: vertical ? 55 : rfNodes.length < WIDE_COLUMNS ? 110 : 200,
    })
    return {
      edges: rfEdges,
      nodes: [
        ...rfNodes.map((n) => ({ ...n, position: places.get(n.id)! })),
        ...headings.map(({ id, x, y, ...data }) => ({
          id, type: 'range', data, position: { x, y }, selectable: false, focusable: false, draggable: false,
        } as unknown as Node<DeviceNodeData>)),
      ],
    }
  }, [topology, vertical, fleet, heights])

  const [scale, setScale] = useState(1)
  const shown = useMemo(() => {
    const at = new Map(nodes.map((node) => [node.id, node]))
    const height = (id: string) => heights.get(id) ?? NODE_HEIGHT
    const width = vertical ? PHONE_WIDTH : NODE_WIDTH
    const names = nodes.filter((node) => node.type === 'device').map(({ id, data, position }): Label => {
      const name = height(id) - 48 - 4 - 16
      return {
        id, x: position.x + width / 2, y: position.y, icon: 48, name, status: 16,
        // A wrapped name fills its column. A short one is at least as wide as the status line.
        width: name > 20 ? width : Math.min(width, Math.max(76, data.hostname.length * 8)),
        urgent: data.status !== 'online' || id === selectedId,
      }
    })
    // Link labels come last, halfway between the two icons.
    const links = edges.flatMap((edge): Label[] => {
      const from = at.get(edge.source), to = at.get(edge.target)
      if (!labels || !edge.label || !from || !to) return []
      const middle = (from.position.y + to.position.y + (vertical ? height(from.id) : 48)) / 2
      return [{ id: edge.id, x: (from.position.x + to.position.x + width) / 2, y: middle - 9 * scale - 4, icon: 0,
        width: String(edge.label).length * 8 + 8, name: 18, status: 0, urgent: false }]
    })
    return placeLabels([...names, ...links], scale)
  }, [nodes, edges, heights, vertical, labels, scale, selectedId])

  const namesHidden = nodes.some((node) => node.type === 'device' && !shown.has(node.id))

  // Changing selection or zoom must not lay the map out again or reset the viewport.
  const displayedNodes = useMemo(() => nodes.map((node) => ({
    ...node,
    className: 'group hover:!z-10 focus-visible:!z-10',
    zIndex: node.data.status === 'online' ? 0 : 1,
    data: node.type === 'device' ? { ...node.data, focused: node.id === selectedId, shown: shown.get(node.id) } : node.data,
  })), [nodes, selectedId, shown])
  const displayedEdges = useMemo(() => edges.map((edge) => ({
    ...edge,
    // React Flow measures a label again only when it is a new element.
    label: shown.has(edge.id) ? <tspan>{edge.label}</tspan> : undefined,
    labelStyle: { ...edge.labelStyle, fontSize: 13 * scale },
  })), [edges, shown, scale])

  // Double-click navigates to device detail
  const onNodeDoubleClick = useCallback(
    (_event: React.MouseEvent, node: Node<DeviceNodeData>) => {
      if (node.type !== 'device') return
      navigate({
        to: '/tenants/$tenantId/devices/$deviceId',
        params: { tenantId, deviceId: node.id },
      })
    },
    [navigate, tenantId],
  )

  // Single-click shows tooltip
  const onNodeClick = useCallback(
    (_event: React.MouseEvent, node: Node<DeviceNodeData>) => {
      if (node.type !== 'device') return
      if (onSelect) return onSelect(node.id)
      setTooltip({
        hostname: node.data.hostname,
        ip: node.data.ip,
        kind: node.data.kind,
        model: node.data.model,
        status: node.data.status,
        uptime: node.data.uptime,
        id: node.id,
      })
    },
    [onSelect],
  )

  // Clear tooltip on pane click
  const onPaneClick = useCallback(() => {
    setTooltip(null)
  }, [])

  // Loading state
  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="flex flex-col items-center gap-3">
          <Loader2 className="h-8 w-8 animate-spin text-accent" />
          <span className="text-sm text-text-muted">Loading topology...</span>
        </div>
      </div>
    )
  }

  // Error state
  if (error) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="rounded-lg border border-error/30 bg-error/5 p-6 text-center max-w-sm">
          <p className="text-sm text-error">Failed to load topology</p>
          <p className="text-xs text-text-muted mt-1">
            {error instanceof Error ? error.message : 'Unknown error'}
          </p>
        </div>
      </div>
    )
  }

  // Empty state
  if (!nodes.length) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="flex flex-col items-center gap-3 text-center">
          <NetworkIcon className="h-12 w-12 text-text-muted/40" />
          <div>
            <p className="text-sm text-text-secondary">No devices found</p>
            <p className="text-xs text-text-muted mt-1">
              Add devices to your tenant to see the network topology.
            </p>
          </div>
        </div>
      </div>
    )
  }

  const diagram = (
    <LabelScale.Provider value={scale}>
      <ReactFlow
        key={vertical ? 'vertical' : 'horizontal'}
        nodes={displayedNodes}
        edges={displayedEdges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onNodeClick={onNodeClick}
        onNodeDoubleClick={onNodeDoubleClick}
        onPaneClick={onPaneClick}
        nodesConnectable={false}
        nodesDraggable={!onSelect}
        fitViewOptions={{ padding: 0.16, maxZoom: 1.25 }}
        fitView
        minZoom={0.08}
        maxZoom={2}
        proOptions={{ hideAttribution: true }}
      >
        <LabelZoom onChange={setScale} />
        <MapControls />
        {!onSelect && !vertical && nodes.length >= MINIMAP_DEVICES && <MiniMap position="top-left"
          nodeColor={(node) => {
            if (node.type !== 'device') return 'transparent'
            const data = node.data as DeviceNodeData
            return data.status === 'online'
              ? 'hsl(var(--success))'
              : data.status === 'offline' ? 'hsl(var(--error))'
              : data.status === 'degraded' || data.status === 'stale' ? 'hsl(var(--warning))' : 'hsl(var(--unknown))'
          }}
          maskColor="hsl(var(--background) / 0.7)"
          className="!bg-panel !border-border"
        />}
      </ReactFlow>
    </LabelScale.Provider>
  )

  return (
    <div className="flex h-full w-full flex-col map-paper" data-testid="topology-map">
      <div className={cn('relative min-h-0 flex-1', vertical && 'pt-11')}>
        {diagram}

        {/* Click tooltip */}
        {tooltip && <NodeTooltip data={tooltip} open={() => navigate({to:'/tenants/$tenantId/devices/$deviceId',params:{tenantId,deviceId:tooltip.id}})} close={() => setTooltip(null)} />}

        <button className="absolute right-3 top-3 border rounded-md bg-panel text-xs px-3 py-2"
          onClick={() => setLabels(!labels)} aria-pressed={labels}>{labels ? 'Hide' : 'Show'} link labels</button>
      </div>
      {/* Legend */}
      <div className="border-t border-border-subtle bg-panel px-4 py-2.5 text-sm text-text-muted">
        <div className="flex flex-wrap items-center gap-2 md:gap-4">
          {['online','degraded','offline','stale','unknown'].map(status => <DeviceStatus key={status} status={status} />)}
          <span className="flex items-center gap-1.5">
            <span className="w-4 border-t-2 border-accent" /> VPN
          </span>
          <span className="flex items-center gap-1.5">
            <span className="w-4 border-t-2" style={{ borderColor: 'hsl(var(--map-link))' }} /> Neighbor
          </span>
          {!!topology?.unread && (
            <span className="text-warning">{counted(topology.unread, 'router', 'routers')} did not answer, so links may be missing</span>
          )}
          {!onSelect && <span className="text-text-muted">Select a device for details</span>}
          {namesHidden && <span className="text-text-secondary">Some names hidden at this zoom</span>}
        </div>
      </div>
    </div>
  )
}
