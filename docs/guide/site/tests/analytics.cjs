// Exercise the published files and real browser requests against an in-memory receiver.
const { assert, boot, fs, path, args } = require('./common.cjs')
const root = path.resolve(args[0])
const host = fs.readFileSync(path.join(root, 'CNAME'), 'utf8').trim()
const site = 'https://' + host
const collector = 'https://telemetry.' + host
const preview = 'https://preview.example.org'

function localFile(route, url) {
  const name = url.pathname.endsWith('/') ? url.pathname + 'index.html' : url.pathname
  return route.fulfill({ path: path.join(root, name) })
}

async function run(browser) {
  const page = await browser.newPage({ serviceWorkers: 'block' })
  page.setDefaultTimeout(4000)
  const views = [], updates = [], errors = []
  let blocked = false
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin === collector) {
      const headers = await request.allHeaders()
      if (headers.cookie || headers.referer) errors.push('Unexpected cookie or referrer')
      if (url.pathname === '/px' && request.method() === 'GET') {
        views.push(Object.fromEntries(url.searchParams))
      } else if (url.pathname === '/px/beacon' && request.method() === 'POST') {
        if (!headers['content-type']?.startsWith('application/x-www-form-urlencoded')) errors.push('Expected a form')
        updates.push(Object.fromEntries(new URLSearchParams(request.postData())))
      } else errors.push('Unexpected collector request')
      if (blocked) return route.abort()
      return route.fulfill({ status: 204 })
    }
    if (![site, preview].includes(url.origin)) {
      errors.push('External asset')
      return route.abort()
    }
    return localFile(route, url)
  })
  await page.context().addCookies([{ name: 'test', value: 'ignore', url: collector }])
  const frame = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  async function expectView(action, expected) {
    const count = views.length
    const sent = page.waitForRequest(r => r.url().startsWith(collector + '/px?'))
    await Promise.all([action(), sent])
    await frame()
    assert.equal(views.length, count + 1)
    assert.equal(views.at(-1).p, expected)
    assert.deepEqual(Object.keys(views.at(-1)).sort(), ['p', 't'])
    assert.ok(views.at(-1).t)
  }
  try {
    // A saved bookmark can contain arbitrary input. Only the resolved topic is reported.
    await expectView(() => page.goto(site + '/?q=omit-me#manual/omit-me'), '/docs.html')
    await expectView(() => page.click('.places [data-place=home]'), '/')
    await expectView(() => page.click('#manual a[href="#manual/unifi"]'), '/docs/unifi.html')
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight))
    await frame()
    await expectView(() => page.goBack(), '/')
    const topic = updates.find(row => row.p === '/docs/unifi.html')
    assert.deepEqual(Object.keys(topic).sort(), ['p', 'sd', 'top'])
    assert.ok(Number(topic.top) > 0)
    assert.equal(Number(topic.sd), 100)
    await expectView(() => page.click('.places [data-place=guide]'), '/#install')
    await page.click('#next')
    await frame()
    assert.equal(views.length, 5, 'Step changes should not inflate visits')
    const prior = updates.length
    const flushed = page.waitForRequest(r => r.url() === collector + '/px/beacon')
    await page.evaluate(() => {
      Object.defineProperty(document, 'hidden', { configurable: true, value: true })
      document.dispatchEvent(new Event('visibilitychange'))
      window.dispatchEvent(new Event('pagehide'))
    })
    await flushed
    await frame()
    assert.equal(updates.length, prior + 1)
    assert.equal(updates.at(-1).p, '/#install')
    await page.evaluate(() => {
      delete document.hidden
      document.dispatchEvent(new Event('visibilitychange'))
      window.dispatchEvent(new Event('pageshow'))
    })
    await frame()
    assert.equal(views.length, 5, 'A resumed tab is still the same visit')
    await expectView(() => page.goto(site + '/agents/?q=omit-me#install'), '/agents/')
    assert.ok(await page.isVisible('#install[open]'))
    assert.doesNotMatch(JSON.stringify([views, updates]), /omit-me/)
    // Old bookmarks resolve before analytics starts. Redirects and previews never report.
    await expectView(async () => {
      await page.goto(site + '/docs.html#web-server', { waitUntil: 'commit' })
      await page.waitForURL(site + '/index.html#manual/https')
    }, '/docs/https.html')
    const before = views.length
    for (const target of [preview + '/', preview + '/agents/', site + '/404.html']) {
      await page.goto(target)
      await frame()
    }
    for (const [key, value] of [['doNotTrack', '1'], ['globalPrivacyControl', true]]) {
      const privatePage = await browser.newPage({ serviceWorkers: 'block' })
      let loaded = false
      await privatePage.route('**/*', r => {
        const url = new URL(r.request().url())
        if (url.origin === site) {
          if (url.pathname === '/analytics.js') loaded = true
          return localFile(r, url)
        }
        errors.push('Privacy signal ignored')
        return r.abort()
      })
      await privatePage.addInitScript(([key, value]) => Object.defineProperty(navigator, key, { value }), [key, value])
      await privatePage.goto(site + '/')
      await privatePage.click('.places [data-place=manual]')
      assert.ok(loaded)
      await privatePage.close()
    }
    assert.equal(views.length, before)
    blocked = true
    await expectView(() => page.goto(site + '/'), '/')
    await expectView(() => page.click('.places [data-place=manual]'), '/docs.html')
    assert.ok(await page.isVisible('#manual'))
    assert.deepEqual(errors, [])
    console.log('Crowbar page views, navigation, engagement, privacy signals and blocked requests passed')
  } finally {
    await page.close()
  }
}

boot().then(async browser => {
  try { await run(browser) } finally { await browser.close() }
}).catch(error => {
  console.error(error)
  process.exitCode = 1
})
