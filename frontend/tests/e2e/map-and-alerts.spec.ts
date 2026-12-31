import { expect, type Page, test } from '@playwright/test'

const fleet = ['Gateway', 'Quarry AP', 'Long-device-name-with-descenders-gyp-01'].map(
  (hostname, i) => ({
    id: 'd' + i, hostname, tenant_id: 'lake', tenant_name: 'Lake County',
    model: 'CCR2004', status: i === 1 ? 'offline' : 'online',
    ip_address: '192.0.2.' + (10 + i), last_seen: new Date().toISOString(),
    last_cpu_load: 12, last_memory_used_pct: 26,
  }),
)
const firing = { id: 'event1', device_id: 'd1', tenant_id: 'lake', device_hostname: 'Quarry AP',
  status: 'firing', severity: 'critical', fired_at: new Date().toISOString(),
  message: 'Missed two simulated status checks', rule_name: 'Device unreachable' }
const activeAlerts = (url: URL) =>
  url.pathname === '/api/tenants/lake/alerts' && url.searchParams.get('status') === 'firing'

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('tod-ui-state', JSON.stringify({
    version: 0, state: { selectedTenantId: 'lake', uiScale: 100 },
  })))
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    const path = url.pathname
    if (path.endsWith('/stream')) return route.fulfill({ contentType: 'text/event-stream', body: ': ready\n\n' })
    if (path === '/api/fleet/workspace' && url.searchParams.get('tenant_id') === 'lake') {
      const empty = { items: [], page: 0, pages: 1, total: 0 }
      return route.fulfill({ json: {
        total: fleet.length, issues: 1, groups: {}, sites: [], missing: false,
        matches: fleet.length, candidates: 0, items: [], current: fleet[1], parent: null,
        directory: { ...empty, items: fleet, total: fleet.length }, related: empty, branches: empty,
      } })
    }
    const responses: Record<string, unknown> = {
      '/api/auth/me': { id: 'admin', role: 'super_admin', tenant_id: null, email: 'test@example.org' },
      '/api/tenants': [{ id: 'lake', name: 'Lake County' }, { id: 'other', name: 'Other' }],
      '/api/tenants/lake/fleet/summary': fleet,
      '/api/tenants/lake/fleet/day': { start: '2026-12-30T00:00:00Z', step_minutes: 15, devices: [] },
      '/api/tenants/lake/topology': {
        ranges: [],
        unread: 0,
        nodes: fleet.map(d => ({ ...d, ip: d.ip_address })),
        edges: [{ source: 'd0', target: 'd1', label: 'ether1' }, { source: 'd0', target: 'd2', label: 'ether2' }],
      },
      '/api/tenants/lake/alerts': activeAlerts(url) ? { items: [firing], total: 1 } : { items: [], total: 0 },
      '/api/tenants/lake/alerts/active-count': { count: 1 },
      '/api/tenants/lake/alert-rules': [],
      '/api/tenants/lake/notification-channels': [],
      '/api/tenants/lake/events': [],
      '/api/tenants/lake/fleet/wireless-issues': [],
      '/api/tenants/lake/fleet/wireless-counts': { native: 0, sites: [] },
    }
    return route.fulfill({ json: responses[path] ?? {} })
  })
})

test.describe('Map marker selection', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true })

  async function openMap(page: Page, count: number) {
    const devices = fleet.slice(0, count).map(device => ({
      ...device, device_type: 'routeros', latitude: 39, longitude: -98,
    }))
    await page.route('**/api/tenants/lake/fleet/summary', route => route.fulfill({ json: devices }))
    await page.route('**/api/fleet/map-status**', route => route.fulfill({ json: { mapped: count, exceptions: {} } }))
    await page.route('**/osm-tiles/**', route => route.fulfill({ status: 204 }))
    await page.goto('/map')
  }

  for (const action of ['tap', 'click'] as const) {
    test('opens the correct device on the first ' + action, async ({ page }) => {
      await openMap(page, 1)
      await page.getByRole('button', { name: 'Gateway' })[action]()
      const selection = page.getByRole('complementary', { name: 'Map selection' })
      await expect(selection.getByRole('link', { name: 'Configuration' })).toHaveAttribute(
        'href', '/tenants/lake/devices/d0?view=configure',
      )
    })
  }

  for (const key of ['Enter', 'Space']) {
    test('offers the cluster device list with ' + key, async ({ page }) => {
      await openMap(page, 2)
      await page.locator('.tod-cluster').press(key)
      const selection = page.getByRole('complementary', { name: 'Map selection' })
      await expect(selection.getByRole('heading', { name: '2 devices' })).toBeVisible()
      await expect(selection.getByRole('button', { name: /Gateway/ })).toBeVisible()
      await expect(selection.getByRole('button', { name: /Quarry AP/ })).toBeVisible()
    })
  }
})

for (const route of ['/topology?map=true', '/operations']) {
  test('device names fit their line boxes on ' + route, async ({ page }) => {
    await page.goto(route)
    const labels = page.locator('.react-flow__node-device strong')
    await expect(labels).toHaveCount(fleet.length)
    await page.evaluate(() => document.fonts.ready)
    for (const label of await labels.all()) {
      const fits = await label.evaluate(el => {
        const height = parseFloat(getComputedStyle(el).lineHeight)
        return el.clientHeight >= height && el.scrollHeight <= el.clientHeight &&
          el.scrollWidth <= el.clientWidth
      })
      expect(fits, await label.textContent() ?? 'device name').toBe(true)
    }
  })
}

test('a super admin sees firing alerts for the selected organization', async ({ page }) => {
  const request = page.waitForRequest(req => activeAlerts(new URL(req.url())))
  await page.goto('/')
  await request
  const attention = page.getByRole('region', { name: 'Needs attention' })
  await expect(attention.getByRole('heading', { name: 'Quarry AP · Device unreachable' })).toBeVisible()
  await expect(attention.getByText('critical', { exact: true })).toBeVisible()
  await expect(attention.getByText(firing.message)).toBeVisible()
  await expect(page.getByText('No active alerts', { exact: true })).toHaveCount(0)
  await page.getByRole('link', { name: '1 active alert', exact: true }).click()
  await expect(page).toHaveURL('/alerts')
  await expect(page.getByText(firing.message)).toBeVisible()
})

test('channel picker separates choices and highlights the current one on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/alert-rules')
  await page.getByRole('button', { name: 'Add Channel' }).click()
  const picker = page.getByRole('group', { name: 'Kind of channel' })
  const choices = picker.getByRole('button')
  await expect(choices).toHaveText(['Email', 'Webhook', 'Slack'])
  const targets = await choices.evaluateAll(buttons => buttons.map(button => {
    const style = getComputedStyle(button)
    return [parseFloat(style.paddingLeft), parseFloat(style.paddingRight), button.clientHeight]
  }))
  for (const [left, right, height] of targets) {
    expect(Math.min(left, right)).toBeGreaterThan(0)
    expect(height).toBeGreaterThanOrEqual(44)
  }
  const inactive = await choices.last().evaluate(button => getComputedStyle(button).backgroundColor)
  await expect(choices.first()).not.toHaveCSS('background-color', inactive)
  await choices.nth(1).press('Enter')
  await expect(choices.nth(1)).toHaveAttribute('aria-pressed', 'true')
  await expect(choices.nth(1)).not.toHaveCSS('background-color', inactive)
  await expect(choices.first()).toHaveCSS('background-color', inactive)
  await page.getByRole('button', { name: 'Cancel' }).click()
})

test('only a successful empty result can show No active alerts', async ({ page }) => {
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  await page.route(activeAlerts, async route => {
    await pending
    await route.fulfill({ json: { items: [], total: 0 } })
  })
  await page.goto('/')
  try {
    await expect(page.getByText('Checking alerts…')).toBeVisible()
    await expect(page.getByText('No active alerts', { exact: true })).toHaveCount(0)
  } finally {
    release()
  }
  await expect(page.getByRole('link', { name: 'No active alerts' })).toBeVisible()
})

test('a failed alert request cannot report No active alerts', async ({ page }) => {
  await page.route(activeAlerts, route => route.fulfill({ status: 503, json: {} }))
  await page.goto('/')
  await expect(page.getByRole('alert').filter({ hasText: 'Alert status unavailable.' })).toBeVisible({ timeout: 14000 })
  await expect(page.getByText('No active alerts', { exact: true })).toHaveCount(0)
})

test('severity counts include alerts beyond the first page', async ({ page }) => {
  await page.route(activeAlerts, route => {
    const severity = new URL(route.request().url()).searchParams.get('severity')
    const total = severity === 'critical' ? 1 : severity === 'warning' ? 200 : 201
    const item = severity === 'critical' ? firing : { ...firing, severity: 'warning' }
    return route.fulfill({ json: { items: [item], total } })
  })
  await page.goto('/')
  await page.getByRole('link', { name: '201 active alerts' }).click()
  await expect(page.getByRole('tab', { name: /^Active\s*201$/ })).toBeVisible()
  for (const [severity, total] of [['Warning', 200], ['Critical', 1]] as const) {
    await page.getByRole('combobox', { name: 'Severity' }).click()
    await page.getByRole('option', { name: severity, exact: true }).click()
    await expect(page.getByRole('tab', { name: new RegExp('^Active\\s*' + total + '$') })).toBeVisible()
  }
})
