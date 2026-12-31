import { Link } from '@tanstack/react-router'
import { ChevronRight } from 'lucide-react'
import type { FleetWorkspace } from '@/lib/api'
import { counted } from '@/lib/utils'
import { places } from '../incidents/incidentWords'
import { duration } from '../incidents/timelineWords'
import { stamp } from './workspaceShared'

type Attention = NonNullable<FleetWorkspace['attention']>

function Age({ since }: { since: string }) {
  return <time dateTime={since} title={stamp(since)}>{duration(since, new Date().toISOString())}</time>
}

export function AttentionList({ tenant, attention }: { tenant: string; attention: Attention }) {
  const { items, total, backup } = attention
  return (
    <section className="ws-attention ws-priorities" aria-label="Needs attention">
      {items.map((item) => (
        <div key={item.id}>
          <Link className="ws-priority" to="/tenants/$tenantId/incidents/$incidentId"
            params={{ tenantId: tenant, incidentId: item.id }}>
            <span aria-hidden className={'ws-dot ' + item.severity} />
            <span>
              <strong>{item.title}</strong>
              {item.clue && <span className="block">{item.clue}</span>}
              <span className="block text-sm text-text-secondary">
                {places(item.devices, item.sites)} · {counted(item.firing, 'active alert', 'active alerts')}
              </span>
            </span>
            <span className="ws-when">
              <span className="capitalize">{item.severity}</span>
              <Age since={item.opened_at} />
            </span>
            <ChevronRight size={17} aria-hidden />
          </Link>
          {item.traffic_device && (
            <Link className="ws-traffic-link" to="/tenants/$tenantId/devices/$deviceId"
              params={{ tenantId: tenant, deviceId: item.traffic_device }} search={{ view: 'traffic' }}>
              View traffic
            </Link>
          )}
        </div>
      ))}
      {backup && (
        <Link className="ws-priority" to="/tenants/$tenantId/devices/$deviceId"
          params={{ tenantId: tenant, deviceId: backup.id }} search={{ view: 'configure', section: 'config' }}>
          <span aria-hidden className="ws-dot warning" />
          <span>
            <strong>{backup.hostname} backup failed</strong>
            <span className="block text-sm text-text-secondary">No successful backup since this attempt.</span>
          </span>
          <span className="ws-when"><Age since={backup.failed_at} /></span>
          <ChevronRight size={17} aria-hidden />
        </Link>
      )}
      {total > items.length && <Link className="ws-all" to="/incidents">All {total} open incidents</Link>}
    </section>
  )
}
