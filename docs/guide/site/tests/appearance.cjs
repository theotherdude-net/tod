const { exercise, assert, path } = require('./common.cjs')

exercise(async (page, url, file) => {
  const bar = () => page.getAttribute('meta[name="theme-color"]', 'content')
  async function expectMode(mode) {
    assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme), mode)
    assert.equal(await bar(), mode === 'light' ? '#f5f5f7' : '#0f0f12')
    assert.equal(await page.getAttribute('#theme', 'aria-label'), mode === 'light' ? 'Use dark theme' : 'Use light theme')
  }
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.goto(url)
  await expectMode('light')
  assert.equal(await page.evaluate(() => localStorage.getItem('tod-site-appearance')), null)
  await page.click('#theme')
  await expectMode('dark')
  await page.reload()
  await expectMode('dark')
  await page.goto(url + '#manual/dude-import')
  await expectMode('dark')
  if (path.basename(file) === 'index.html') {
    await page.goto(new URL('agents/index.html', url).href)
    await expectMode('dark')
    await page.click('#theme')
    await expectMode('light')
    await page.goto(url)
    await expectMode('light')
    await page.click('#theme')
  }
  await page.evaluate(() => localStorage.setItem('tod-site-appearance', 'unknown'))
  await page.reload()
  await expectMode('light')
  await page.addInitScript(() => {
    Object.defineProperty(window, 'localStorage', {
      configurable: true,
      get() { throw new DOMException('Disabled', 'SecurityError') },
    })
  })
  await page.goto(url + '?private')
  await expectMode('light')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.click('#menu')
  await page.click('#theme-menu')
  await expectMode('dark')
  await page.reload()
  await expectMode('light')
  console.log(path.basename(file), 'dark OS, saved choice, unknown value and blocked storage passed')
}).catch((e) => {
  console.error(e.stack.slice(0, 720))
  process.exitCode = 1
})
