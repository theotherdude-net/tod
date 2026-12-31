import type { SiteResponse } from '@/lib/api'

type Counted = Pick<SiteResponse, 'device_count' | 'online_count'>

export const onlineWords = ({ device_count: all, online_count: up }: Counted) =>
  !all ? 'No devices' : up === all ? `All ${all} online` : `${up} of ${all} online`

export const onlineColor = ({ device_count: all, online_count: up }: Counted) =>
  !all ? 'text-text-muted' : up === all ? 'text-success' : up ? 'text-warning' : 'text-error'
