// Inspect the actual links without downloading from GitHub during a build.
const { exercise, assert, path, fs } = require('./common.cjs')
const release = fs.readFileSync(path.resolve(__dirname, '../../../../RELEASE'), 'utf8').trim()
assert.match(release, /^10\.\d+\.\d+$/)
const repo = 'https://github.com/theotherdude-net/tod'
const tag = repo + '/releases/tag/v' + release
const archive = repo + '/releases/download/v' + release + '/tod-' + release + '.tar.gz'
const checksum = archive + '.sha256'

async function checkDownload(page, link, target) {
  const filename = path.basename(target)
  await page.route(target, (route) =>
    route.fulfill({
      headers: { 'Content-Disposition': 'attachment; filename="' + filename + '"' },
      contentType: 'application/octet-stream',
      body: 'local test',
    }),
  )
  const event = page.waitForEvent('download')
  await link.press('Enter')
  const file = await event
  assert.equal(file.url(), target)
  assert.equal(file.suggestedFilename(), filename)
  await file.delete()
}

exercise(async (page, url) => {
  await page.goto(url)
  await page.evaluate(() => document.fonts.ready)
  const home = page.locator('#home .actions')
  const download = home.getByRole('link', { name: 'Download V10', exact: true })
  assert.equal(await download.count(), 1, 'The homepage needs a direct Download V10 link')
  assert.equal(await download.getAttribute('href'), archive)
  const setup = home.getByRole('link', { name: 'Setup guide', exact: true })
  assert.equal(await setup.getAttribute('href'), '#goal')
  assert.equal(await home.locator('.play').getAttribute('href'), '#full/goal')

  for (const width of [320, 360, 390, 430, 720, 721, 768, 900, 1024, 1280, 1440]) {
    await page.setViewportSize({ width, height: 800 })
    const a = await download.boundingBox()
    const b = await setup.boundingBox()
    assert(a && b && a.height >= 44 && b.height >= 44, 'Missing large action at ' + width)
    assert(a.x + a.width <= b.x && Math.abs(a.y - b.y) <= 2, 'Keep download beside setup at ' + width)
    for (const size of ['100%', '150%']) {
      const fits = await page.evaluate((size) => {
        document.documentElement.style.fontSize = size
        return document.documentElement.scrollWidth <= innerWidth
      }, size)
      assert(fits, 'Overflow at ' + width + ' and ' + size)
    }
    await page.evaluate(() => { document.documentElement.style.fontSize = '' })
    const mobile = width <= 720
    if (mobile) await page.click('#menu')
    const nav = page.locator(mobile ? '#navigation' : '.places')
    const github = nav.getByRole('link', { name: 'GitHub', exact: true })
    assert(await github.isVisible(), 'GitHub missing from navigation at ' + width)
    assert.equal(await github.getAttribute('href'), repo)
    if (mobile) await page.keyboard.press('Escape')
  }

  await checkDownload(page, download, archive)
  await setup.click()
  await page.waitForURL(url + '#goal')
  await page.click('#next')
  await page.waitForURL(url + '#gather')
  await checkDownload(page, page.locator('#gather a[href="' + checksum + '"]'), checksum)
  for (const selector of ['#gather', '#topic-quickstart', '#topic-agent-install']) {
    if (selector === '#topic-quickstart') {
      await page.goto(url + '#manual/quickstart')
      const details = page.locator(selector + ' details').filter({ hasText: 'Where do I get the files?' })
      if (!(await details.evaluate((el) => el.open))) await details.locator('summary').click()
    } else if (selector === '#topic-agent-install') {
      await page.goto(url + '#manual/agent-install')
    }
    for (const href of [archive, checksum, tag]) {
      const link = page.locator(selector + ' a[href="' + href + '"]')
      assert(await link.isVisible(), selector + ' missing ' + href)
    }
  }
  const reader = await page.context().browser().newPage({ javaScriptEnabled: false, offline: true })
  reader.setDefaultTimeout(5000)
  try {
    await reader.goto(url)
    assert(await reader.locator('#home a[href="' + archive + '"]').isVisible())
    assert(await reader.locator('#welcome footer a[href="' + repo + '"]').isVisible())
    for (const topic of ['quickstart', 'agent-install']) {
      await reader.goto(new URL('docs/' + topic + '.html', url).href)
      if (topic === 'quickstart') {
        await reader.getByText('Where do I get the files?', { exact: true }).click()
      }
      for (const file of [archive, checksum, tag]) {
        assert(await reader.locator('a[href="' + file + '"]').isVisible(), topic + ' missing ' + file)
      }
    }
  } finally {
    await reader.close()
  }
  console.log('Archive, checksum, GitHub, keyboard downloads, 11 widths and script-free pages passed.')
}).catch((error) => {
  console.error(error)
  process.exitCode = 1
})
