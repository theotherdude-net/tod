const { boot, path, fs } = require('./common.cjs')
const save = (file, obj) => fs.writeFileSync(file, JSON.stringify(obj, null, 2) + '\n')
const { pathToFileURL } = require('node:url')
const assert = require('node:assert/strict')
const file = path.resolve(process.argv[2] || 'build/TOD-V10/index.html')
const dest = process.argv[3] || 'site/qa/lookups'
fs.mkdirSync(dest, { recursive: true })
const cases = {
  'self hosted': 'manual/evaluate',
  'self-hosted': 'manual/evaluate',
  'selfhosted': 'manual/evaluate',
  'self hosting': 'manual/evaluate',
  'self-hosted server': 'manual/evaluate',
  'Can I self-host TOD?': 'manual/evaluate',
  'Is TOD self hosted?': 'manual/evaluate',
  'on premises': 'manual/evaluate',
  'on-prem': 'manual/evaluate',
  'on premise': 'manual/evaluate',
  'my own server': 'manual/evaluate',
  'run TOD on my own server': 'manual/evaluate',
  'self hosted UniFi': 'manual/unifi',
  'UniFi self-hosted server': 'manual/unifi',
  'WinBox port': 'manual/remote-access',
  'Winbox permissions': 'manual/remote-access',
  'win box in my browser': 'manual/remote-access',
  '8291': 'manual/remote-access',
  'traceroute': 'manual/checks',
  'network checks': 'manual/checks',
  'free device limit': 'manual/licensing',
  'Where do I download the archive?': 'gather',
  'download TOD': 'gather',
  'source archive': 'gather',
  'GitHub releases': 'gather',
  'checksum': 'verify-files',
  sha256sum: 'verify-files',
  'AI agent checklist': 'manual/agent-install',
  'agent checklist': 'manual/agent-install',
  'installation checklist': 'manual/agent-install',
  '--collector-ip': 'manual/agent-install',
  TOD_TAG: 'manual/agent-install',
  FIRST_ADMIN_PASSWORD: 'first-password',
  'MSP': 'manual/licensing',
  'add to home screen': 'manual/phone',
  ports: 'manual/deployment',
  'air gap': 'manual/evaluate',
  privacy: 'manual/evaluate',
  compatibility: 'manual/evaluate',
  FastTrack: 'manual/traffic-flows',
  'SNMPv3': 'manual/credentials',
  'SNMP v3': 'manual/credentials',
  BSL: 'manual/licensing',
  'certificate expiry': 'manual/checks',
  check_targets: 'manual/checks',
  'remote syslog': 'manual/remote-telemetry',
  'add unifi': 'manual/unifi',
  'how to add unifi': 'manual/unifi',
  'UniFi controller': 'manual/unifi',
  'setup syslog': 'manual/syslog',
  'how to set up syslog': 'manual/syslog',
  'log messages': 'manual/logs-and-traps',
  trap: 'manual/traps',
  'SNMP traps': 'manual/traps',
  IPFIX: 'manual/flow-setup',
  netflow: 'manual/flow-setup',
  'traffic flow': 'manual/flow-setup',
  'flow setup': 'manual/flow-setup',
  'top talkers': 'manual/traffic-flows',
  channel: 'manual/channels',
  'set up alerts': 'manual/alerts',
  'create an alert': 'manual/alerts',
  'email alerts': 'manual/channels',
  'mute alerts': 'manual/maintenance',
  'map import': 'manual/dude-import',
  'open dude export': 'manual/dude-import',
  'dude devices': 'manual/dude-monitoring',
  'remote poller': 'manual/remote-agent',
  'windows agent': 'manual/remote-agent',
  'linux agent': 'manual/remote-agent',
  'agent.json': 'manual/remote-agent',
  'build agent from source': 'manual/agent-build',
  'windows build': 'manual/agent-build',
  'linux build': 'manual/agent-build',
  'compact': 'passwords',
  'database profile': 'passwords',
  'web server': 'confirm-install',
  'test https': 'manual/https',
  'check services': 'manual/deployment',
  'add collector': 'manual/collector',
  'The Dude': 'manual/dude-import',
  'the dude import': 'manual/dude-import',
  'map backup': 'manual/dude-import',
  'add device': 'manual/devices',
  'browser winbox': 'manual/remote-access',
  SSH: 'manual/remote-access',
  'SSH key': 'manual/credentials',
  'SSH key profile': 'manual/credentials',
  'import private key': 'manual/credentials',
  'replace SSH key': 'manual/credentials',
  'SSH key for backups': 'manual/credentials',
  'routeros commands': 'review-block',
  paste: 'paste',
  'copy commands': 'copy-own',
  'EmergEncy Kit': 'manual/sign-in',
  MFA: 'manual/sign-in',
  'QR code': 'manual/phone',
  PWA: 'manual/phone',
  'use my phone': 'manual/phone',
  'phone login': 'manual/phone',
  iphone: 'manual/phone',
  android: 'manual/phone',
  restore: 'manual/restore-device',
  'server backup': 'manual/server-backup',
  'change password': 'manual/account',
  'upgrade tod': 'manual/install-and-upgrade',
  pricing: 'manual/licensing',
  'pilot': 'manual/evaluate',
  'branches': 'manual/sites',
  'branch offices': 'manual/sites',
  'evaluate TOD': 'manual/evaluate',
  'buying TOD': 'manual/evaluate',
  'ISP license': 'manual/licensing',
  'WISP': 'manual/licensing',
  'multi-tenant': 'manual/licensing',
  'MSP pricing': 'manual/licensing',
  'compare backups': 'manual/configuration-comparison',
  'check for updates': 'manual/install-and-upgrade',
  incident: 'manual/incidents',
  'add a site': 'manual/sites',
  'API key': 'manual/api-keys',
  'connect proxmox': 'manual/proxmox',
  wireguard: 'manual/wireguard-services',
  'PWA installation': 'manual/phone',
  login: 'manual/sign-in',
  'new router': 'manual/devices',
  channels: 'manual/channels',
  notifications: 'manual/channels',
  'restore backup': 'manual/restore-device',
  'reset password': 'manual/account',
  'device logs': 'manual/logs-and-traps',
  'port errors': 'manual/link-health',
  'planned outage': 'manual/maintenance',
  'temporarily disable alerts': 'manual/maintenance',
  'lost secret key': 'manual/account',
  'forgot password': 'manual/account',
  'login on my phone': 'manual/phone',
  'Uni-Fi site': 'manual/unifi',
  'How do I add a new router?': 'manual/devices',
  'port flapping': 'manual/link-health',
  'API reference': 'manual/api-key-routes',
  'server restore': 'manual/server-restore',
  'health/ready': 'readiness',
  'docker compose': 'readiness',
  caddy: 'caddy-site',
  firmware: 'manual/firmware',
  permissions: 'manual/users',
}
async function go() {
  const b = await boot()
  try {
    const p = await b.newPage({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' })
    await p.route(/^https?:/, (r) => r.abort())
    await p.goto(pathToFileURL(file).href + '#manual')
    await p.click('#search')
    const records = await p.evaluate(
      (cases) =>
        Object.entries(cases).map(([q, want]) => {
          const input = document.querySelector('#query')
          input.value = q
          input.dispatchEvent(new Event('input', { bubbles: true }))
          const matches = Array.from(document.querySelectorAll('.results a'), (a) => a.hash.slice(1))
          return {
            q,
            want,
            rank: matches.indexOf(want) + 1,
            results: matches.length,
            first: matches.slice(0, 2),
          }
        }),
      cases,
    )
    save(dest + '/search.json', records)
    for (const r of records.filter((s) => s.rank !== 1))
      console.log(r.q, '→', r.first.join(', '), '(wanted rank ' + r.rank + ')')
    console.log(
      records.length,
      'lookups,',
      records.filter((r) => r.rank === 1).length,
      'first,',
      records.filter((r) => r.rank && r.rank <= 3).length,
      'in top three,',
      records.filter((r) => !r.results).length,
      'empty',
    )
    const labels = await p.evaluate(() => {
      const docs = [...document.querySelectorAll('#reference article')].map((a) => [
        a.querySelector('h1').textContent,
        'manual/' + a.dataset.ref,
      ])
      const lessons = JSON.parse(document.querySelector('#guide').textContent).steps.map((a) => [
        a.title,
        a.id,
      ])
      const bad = []
      for (const [label, target] of [...docs, ...lessons]) {
        const input = document.querySelector('#query')
        input.value = label
        input.dispatchEvent(new Event('input', { bubbles: true }))
        const result = document.querySelector('.results a')?.hash.slice(1)
        if (result !== target) bad.push({ label, result, target })
      }
      return { bad, total: docs.length + lessons.length }
    })
    console.log(labels.total, 'exact title lookups,', labels.bad.length, 'misroutes', labels.bad.slice(0, 5))
    assert.equal(labels.total, 112)
    assert.deepEqual(labels.bad, [])
    assert.equal(records.length, 147)
    assert.equal(
      records.filter((r) => !r.results).length,
      0,
      'All established operator queries should reach a topic',
    )
    for (const r of records) assert.equal(r.rank, 1, r.q + ' should lead to ' + r.want)
    for (const q of [
      'how to add unifi',
      'top talkers',
      'PWA',
      'server backup',
      'reset password',
      'forgot password',
      'lost secret key',
      'pilot',
      'branches',
      'ISP license',
      'Where do I download the archive?',
      'AI agent checklist',
      '--collector-ip',
      'multi-tenant',
    ]) {
      await p.fill('#query', q)
      const row = records.find((r) => r.q === q)
      await p.keyboard.press('Enter')
      await p.waitForURL('**#' + row.want)
      const topic = row.want.startsWith('manual/') ? '#topic-' + row.want.split('/')[1] : '#' + row.want
      assert(await p.isVisible(topic + ' h1'))
      if (q === '--collector-ip')
        assert(await p.isVisible('#topic-agent-install details[open] pre'))
      if (q === 'PWA')
        assert(await p.locator('#topic-phone details[open]').filter({ hasText: 'PWA' }).count())
      if (row.want === 'manual/account')
        assert(
          await p.locator('#topic-account details[open]').filter({ hasText: 'previously encrypted' }).count(),
        )
      await p.click('#search')
    }
    await p.fill('#query', 'not-a-known-article-zzzx24')
    assert.equal(await p.locator('.results a').count(), 0)
    await p.keyboard.press('Escape')
  } finally {
    await b.close()
  }
}
go().catch((e) => {
  console.error(e.message.slice(0, 300))
  process.exitCode = 1
})
