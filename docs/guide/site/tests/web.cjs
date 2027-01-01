const { exercise, assert, fs, path, save } = require('./common.cjs')
exercise(async (p, url, file) => {
  async function followBlogBookmark(page, route) {
    await page.goto(new URL('blog/' + route, url).href, { waitUntil: 'commit' })
    await page.waitForURL(url, { waitUntil: 'domcontentloaded' })
    assert.ok(await page.isVisible('#home h1'), route)
  }
  await followBlogBookmark(p, 'index.html')
  await followBlogBookmark(p, 'v9-12-1.html?from=archive#manual')
  const routes = {
    'docs.html': 'manual',
    'docs.html#dude-maps': 'manual/dude-import',
    'docs.html#web-server': 'manual/https',
    'docs.html#ai-agent-access': 'manual/api-keys',
    'docs.html#monitoring': 'manual/alerts',
    'docs.html#upgrade-readiness': 'manual/system-health',
    'docs.html#deployment': 'manual/deployment',
    'docs.html#terminal-tools': 'manual/terminal',
    'docs.html#optional-monitoring': 'manual/system-health',
    'docs.html#capacity-forecast': 'manual/capacity-forecast',
    'docs.html#downstream-monitoring': 'manual/downstream-monitoring',
    'docs.html#device-management': 'manual/devices',
    'docs.html#updating-tod': 'manual/install-and-upgrade',
    'docs.html#quickstart': 'manual/quickstart',
    'docs.html#dude-import': 'manual/dude-import',
    'docs/deployment.html#updating': 'manual/install-and-upgrade',
    'docs/deployment.html#backup-and-restore': 'manual/server-backup',
    'docs/user-guide.html#system-health-915': 'manual/system-health',
    'docs/api.html#ai-agent-access': 'manual/api-keys',
    'docs/dude-import.html#import-a-full-the-dude-database': 'manual/dude-import',
    'docs/unifi.html': 'manual/unifi',
    'docs/devices.html#set-up-a-routeros-ssh-key': 'manual/credentials',
    'docs/devices.html#replace-or-detach-a-key': 'manual/credentials',
    'docs/configuration.html#ssh-authentication-and-ports': 'manual/credentials',
    'docs/firmware.html#ssh-authentication': 'manual/credentials',
    'docs/firmware.html#set-up-an-ssh-key-in-v1001': 'manual/credentials',
    'docs/local-agent.html': 'manual/local-agent',
    'docs.html#__proto__': 'manual',
    'docs.html#//example.com': 'manual',
  }
  const list = []
  for (const [route, hash] of Object.entries(routes)) {
    await p.goto(new URL(route, url).href, { waitUntil: 'commit' })
    await p.waitForURL(url + '#' + hash, { waitUntil: 'domcontentloaded' })
    const topic = hash.split('/')[1]
    if (topic) assert.ok(await p.isVisible('#topic-' + topic + ' h1'), route)
    else assert.ok(await p.isVisible('#manual'))
    list.push(route)
  }
  await p.addInitScript(() =>
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async (t) => (window.lastText = t) },
    }),
  )
  await p.goto(url)
  const title = 'Guides for your AI agent'
  await p.locator('#welcome footer').getByRole('link', { name: title, exact: true }).click()
  await p.waitForURL(new URL('agents/index.html', url).href)
  assert.equal(await p.textContent('h1'), title)
  assert.equal(await p.locator('details[open]').count(), 0)
  const keys = await p.locator('details').evaluateAll((items) => items.map((item) => item.id))
  assert.equal(keys.length, 16)
  for (const key of keys) {
    await p.click('#' + key + ' summary')
    assert.equal(await p.getAttribute('#' + key + ' [download]', 'href'), 'V10/' + key + '.md')
    await p.click('#' + key + ' button')
    const got = await p.evaluate(() => window.lastText)
    assert.equal(
      got.trim(),
      fs.readFileSync(path.resolve(path.dirname(file), 'agents/V10', key + '.md'), 'utf8').trim(),
    )
    const [download] = await Promise.all([
      p.waitForEvent('download', { timeout: 5000 }),
      p.click('#' + key + ' [download]'),
    ])
    assert.equal(download.suggestedFilename(), key + '.md')
    assert.deepEqual(
      fs.readFileSync(await download.path()),
      fs.readFileSync(path.resolve(path.dirname(file), 'agents/V10', key + '.md')),
    )
    await p.click('#' + key + ' summary')
  }
  await p.goto(new URL('agents/index.html#install', url).href)
  assert.ok(await p.locator('details#install[open] #install-prompt').isVisible())
  await p.goto(url + '#manual/agent-install')
  const install = p.locator('#topic-agent-install')
  await install.locator('summary').click()
  await install.locator('button.copy').click()
  assert.equal(
    (await p.evaluate(() => window.lastText)).trim(),
    fs.readFileSync(path.resolve(path.dirname(file), 'agents/V10/install.md'), 'utf8').trim(),
  )
  await p.goto(url + '#install')
  assert.ok(await p.isVisible('#instructions article.current h1'))
  await p.goto(url + '#pricing')
  await p.waitForSelector('#topic-licensing h1')
  await p.goto(url + '#help')
  await p.waitForSelector('#topic-support h1')
  const staticPage = await p
    .context()
    .browser()
    .newPage({ javaScriptEnabled: false, viewport: { width: 390, height: 844 } })
  const beyond = []
  await staticPage.route(/^https?:/, (r) => {
    beyond.push(r.request().url())
    return r.abort()
  })
  try {
    await followBlogBookmark(staticPage, 'why-this-exists.html')
    await staticPage.goto(new URL('docs.html', url).href)
    assert.ok(await staticPage.isVisible('a[href="docs/unifi.html"]'))
    await staticPage.click('a[href="docs/unifi.html"]')
    const h = await staticPage.textContent('h1')
    assert.match(h, /UniFi/)
    assert.ok(await staticPage.isVisible('summary'))
    assert.deepEqual(beyond, [])
  } finally {
    await staticPage.close()
  }
  save('routes', { routes, list })
  console.log(list.length, 'direct links, 3 previous home links, 16 guides and script-free fallback passed')
}).catch((e) => {
  console.error(e.stack.slice(0, 800))
  process.exitCode = 1
})
