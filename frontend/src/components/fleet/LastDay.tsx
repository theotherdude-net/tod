import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { metricsApi, type FleetDay } from '@/lib/api'
import { formatBps } from '@/lib/formatBps'
import { counted } from '@/lib/utils'
import { useUIStore } from '@/lib/store'
import { stamp } from './workspaceShared'

const ROW = 2
const FRINGE = 12
type Spot = { device: number; quarter: number }

/** What one quarter hour of one device was, in words. */
function said(day: FleetDay, { device, quarter }: Spot) {
  const d = day.devices[device]
  const at = stamp(new Date(Date.parse(day.start) + quarter * day.step_minutes * 60000).toISOString())
  const mark = d.day[quarter]
  const what =
    mark === 'x' ? 'not responding'
      : mark === '.' ? 'no traffic reading'
        : mark === '0' || !d.peak_bps ? 'almost no traffic'
          : 'about ' + formatBps((d.peak_bps * Number(mark)) / 9)
  return `${d.hostname}, ${at}: ${what}`
}

/** The times down the side: every sixth hour of the viewer's day, and now. None is close enough to touch another. */
function hours(day: FleetDay, quarters: number) {
  const marks: { quarter: number; words: string }[] = []
  for (let quarter = 0; quarter < quarters - 9; quarter++) {
    const at = new Date(Date.parse(day.start) + quarter * day.step_minutes * 60000)
    if (at.getHours() % 6 || at.getMinutes() >= day.step_minutes) continue
    marks.push({ quarter, words: ['Midnight', '6 am', 'Noon', '6 pm'][at.getHours() / 6] })
  }
  return [...marks, { quarter: quarters - 1, words: 'Now' }]
}

/** Threads side by side, with a gap between sites. Many sites share a fixed part of the width. */
function layout(day: FleetDay, width: number) {
  const names = day.devices.map((d) => d.site_name)
  const breaks = names.filter((name, i) => i > 0 && name !== names[i - 1]).length
  const gap = breaks ? Math.min(12, (width * 0.15) / breaks) : 0
  const thread = (width - gap * breaks) / day.devices.length
  const sites: { name: string | null; x: number; width: number }[] = []
  let x = 0
  const at = names.map((name, i) => {
    if (i > 0 && name !== names[i - 1]) x += gap
    if (i === 0 || name !== names[i - 1]) sites.push({ name, x, width: 0 })
    const start = x
    x += thread
    sites[sites.length - 1].width = x - sites[sites.length - 1].x
    return start
  })
  return { at, thread, sites }
}

export function LastDay({ tenant }: { tenant: string }) {
  const { data, isError, refetch } = useQuery({
    queryKey: ['fleet-day', tenant],
    queryFn: () => metricsApi.fleetDay(tenant),
    staleTime: 5 * 60_000,
    refetchInterval: 15 * 60_000,
  })
  if (isError) {
    return (
      <section className="ws-box ws-day">
        <h2>The last 24 hours</h2>
        <p role="alert">Could not load. <button type="button" className="underline" onClick={() => refetch()}>Retry</button></p>
      </section>
    )
  }
  // One thread is not a cloth. A single device's day is on its own page.
  if (!data || data.devices.length < 2) return null
  return <Cloth day={data} />
}

function Cloth({ day }: { day: FleetDay }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const navigate = useNavigate()
  const theme = useUIStore((s) => s.theme)
  const [width, setWidth] = useState(0)
  const [spot, setSpot] = useState<Spot | null>(null)
  const quarters = day.devices[0].day.length
  const height = quarters * ROW + FRINGE
  const plan = useMemo(() => layout(day, width || 1), [day, width])

  useEffect(() => {
    const watched = canvas.current
    if (!watched || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => setWidth(watched.clientWidth))
    observer.observe(watched)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const c = canvas.current
    const g = width ? c?.getContext('2d') : null
    if (!c || !g) return
    const sharp = window.devicePixelRatio || 1
    c.width = width * sharp
    c.height = height * sharp
    g.setTransform(sharp, 0, 0, sharp, 0, 0)
    const look = getComputedStyle(c)
    const color = (name: string, alpha = 1) => `hsl(${look.getPropertyValue(name).trim()} / ${alpha})`
    const down = color('--tod-dot-error')
    // Two depths of each shade, laid alternately, are what make it look woven.
    const shade = Array.from({ length: 10 }, (_, level) =>
      [0, 0.035].map((over) => color('--accent', 0.07 + over + level * 0.075)))
    const seam = plan.thread > 5 ? 1.5 : 0
    day.devices.forEach((d, i) => {
      const x = plan.at[i]
      for (let q = 0; q < quarters; q++) {
        const mark = d.day[q]
        if (mark === '.') continue
        g.fillStyle = mark === 'x' ? down : shade[Number(mark)][(q + i) % 2]
        g.fillRect(x, q * ROW, plan.thread - seam, ROW)
      }
      // Loose ends: this thread is still running.
      if (d.status === 'online') {
        g.fillStyle = color('--text-muted', 0.45)
        for (let k = 0; k < Math.max(1, Math.floor((plan.thread - seam) / 4)); k++)
          g.fillRect(x + k * 4, quarters * ROW + 2, Math.min(1, plan.thread), FRINGE - 4 - ((k + i) % 3))
      }
    })
  }, [day, height, plan, quarters, theme, width])

  const open = (device: number) => void navigate({ to: '/', search: { device: day.devices[device].id } })
  const under = (e: React.MouseEvent): Spot => {
    const box = e.currentTarget.getBoundingClientRect()
    const x = e.clientX - box.left
    const after = plan.at.findIndex((start) => start > x)
    return {
      device: after === -1 ? day.devices.length - 1 : Math.max(0, after - 1),
      quarter: Math.min(quarters - 1, Math.max(0, Math.floor((e.clientY - box.top) / ROW))),
    }
  }
  const keys: Record<string, [number, number]> = {
    ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1],
  }
  const onKeyDown = (e: React.KeyboardEvent) => {
    const move = keys[e.key]
    if (move) {
      e.preventDefault()
      const from = spot ?? { device: 0, quarter: quarters - 1 }
      setSpot({
        device: Math.min(day.devices.length - 1, Math.max(0, from.device + move[0])),
        quarter: Math.min(quarters - 1, Math.max(0, from.quarter + move[1])),
      })
    } else if (e.key === 'Enter' && spot) open(spot.device)
  }
  const stopped = day.devices.filter((d) => d.day.includes('x')).length
  return (
    <section className="ws-box ws-day">
      <h2>The last 24 hours</h2>
      <p className="ws-day-read" aria-live="polite">
        {spot ? said(day, spot)
          : `Each column is one device. Time runs down to now. ${stopped
            ? counted(stopped, 'device', 'devices') + ' stopped responding, shown in red.' : 'Nothing stopped responding.'}`}
      </p>
      <p className="ws-day-key">
        <span aria-hidden className="ws-day-scale" /> Quiet to busy
        <span aria-hidden className="ws-day-red" /> Not responding
      </p>
      <div className="ws-day-frame">
        <div className="ws-day-hours" aria-hidden>
          {hours(day, quarters).map((h) => <span key={h.quarter} style={{ top: h.quarter * ROW }}>{h.words}</span>)}
        </div>
        <div className="ws-day-cloth">
          <canvas
            ref={canvas}
            role="img"
            tabIndex={0}
            style={{ height }}
            aria-label={`The last 24 hours of ${day.devices.length} devices. Use the arrow keys to read one and Enter to open it.`}
            onMouseMove={(e) => setSpot(under(e))}
            onMouseLeave={() => setSpot(null)}
            onBlur={() => setSpot(null)}
            onClick={(e) => open(under(e).device)}
            onKeyDown={onKeyDown}
          />
          {/* Apart from the drawing, so that pointing at the cloth does not draw it again. */}
          {spot && (
            <span aria-hidden className="ws-day-spot" style={{
              width: Math.max(plan.thread, 4), height: ROW + 6,
              transform: `translate(${plan.at[spot.device]}px, ${spot.quarter * ROW - 3}px)`,
            }} />
          )}
          <div className="ws-day-sites" aria-hidden>
            {plan.sites.map((site, i) => (
              <span key={i} title={site.name ?? 'No site'}
                style={{ width: site.width, marginRight: (plan.sites[i + 1]?.x ?? site.x + site.width) - site.x - site.width }}>
                {site.width > 44 && (site.name ?? 'No site')}
              </span>
            ))}
          </div>
        </div>
      </div>
    </section>
  )
}
