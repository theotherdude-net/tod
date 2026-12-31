import L from 'leaflet'

export function createClusterIcon(cluster: L.MarkerCluster): L.DivIcon {
  const children = cluster.getAllChildMarkers()
  const count = children.length
  let online = 0, offline = 0, maintenance = 0
  for (const marker of children) {
    switch (marker.getIcon().options.className) {
      case 'tod-marker-online': online++; break
      case 'tod-marker-offline': offline++; break
      case 'tod-marker-maintenance': maintenance++; break
    }
  }
  const unknown = count - online - offline - maintenance
  const tone = offline ? (online || unknown ? 'warning' : 'error')
    : online ? 'success' : unknown ? 'unknown' : 'info'
  const label = `${online} online · ${offline} offline · ${maintenance} maintenance${unknown ? ' · ' + unknown + ' unknown' : ''}`
  const size = count < 10 ? 34 : count < 100 ? 40 : 48
  return L.divIcon({
    className: 'tod-cluster',
    html: `<span title="${label}" aria-label="${label}" role="img"
      style="background:hsl(var(--${tone}))">${count}${offline ? `<b>${offline}↓</b>` : ''}</span>`,
    iconSize: [size, size],
  })
}
