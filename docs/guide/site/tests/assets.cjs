const { exercise, assert, path, fs, save } = require('./common.cjs')
const { fileURLToPath } = require('node:url')
exercise(async (p, base, file) => {
  const files = []
  p.on('request', (r) => {
    if (r.url().startsWith('file:')) files.push(path.relative(path.dirname(file), fileURLToPath(r.url())))
  })
  await p.emulateMedia({ colorScheme: 'dark' })
  await p.goto(base)
  await p.evaluate(() => document.fonts.ready)
  await p.locator('[data-screen="overview"] img').evaluate((img) => img.decode())
  const report = await p.evaluate(() => {
    const all = (q) => Array.from(document.querySelectorAll(q))
    const info = JSON.parse(document.getElementById('guide').textContent)
    const ready = all('article img').filter((i) => i.complete && i.naturalWidth)
    const active = document.querySelector('[data-screen="overview"] img').currentSrc
    const visible = ready.filter((i) => i.offsetWidth || i.currentSrc !== active).length
    return {
      embedded: !info.films.full.src,
      shots: all('article img').length,
      visible,
      eager: all('article img').filter(
        (i) =>
          i.loading !== 'lazy' ||
          !i.alt ||
          (!i.width && !i.getAttribute('width')) ||
          !i.getAttribute('height'),
      ).length,
      linked: all('article img').filter((i) => i.src.startsWith('file:')).length,
      icons: all('link[rel*=icon]').length,
      hasVideo: !!document.querySelector('video').currentSrc,
    }
  })
  report.files = files.slice()
  report.bytes = fs.statSync(file).size
  console.log(report)
  if (report.embedded) {
    assert.equal(report.linked, 0)
    assert.equal(files.length, 1)
  } else {
    assert.ok(report.bytes < 450 * 1024, 'Folder build should leave heavy images on disk')
    assert.equal(report.linked, report.shots)
    assert.equal(report.files.filter((x) => x.startsWith('images/') || x.startsWith('media/')).length, 0)
    assert.deepEqual(
      report.files.filter((x) => x.startsWith('figures/')),
      ['figures/overview-light.webp'],
    )
  }
  assert.equal(report.eager, 0, 'Article images need dimensions and native lazy loading')
  assert.equal(report.icons, 2)
  assert.equal(report.hasVideo, false)
  assert.equal(report.visible, 0)
  const count = files.length
  await p.click('.featured a[href="#manual/syslog"]')
  await p.locator('#topic-syslog .walkthrough figure:not([hidden]) img').evaluate((i) => i.decode())
  if (!report.embedded) assert.ok(files.slice(count).includes('figures/syslog.png'))
  const before = await p.$$eval('.catalog details[open]', (nodes) =>
    nodes.map((n) => n.querySelector('summary').textContent),
  )
  assert.ok(before.includes('Settings'))
  const open = await p.evaluate(() => {
    dispatchEvent(new Event('beforeprint'))
    const ok = Array.from(document.querySelectorAll('#topic-syslog details')).every((d) => d.open)
    dispatchEvent(new Event('afterprint'))
    return ok
  })
  assert.ok(open)
  assert.deepEqual(
    await p.$$eval('.catalog details[open]', (nodes) =>
      nodes.map((n) => n.querySelector('summary').textContent),
    ),
    before,
  )
  save('assets-' + path.basename(file), report)
}).catch((e) => {
  console.error(e.stack.slice(0, 850))
  process.exitCode = 1
})
