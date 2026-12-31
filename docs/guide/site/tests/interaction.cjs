const { exercise, fs, path, assert, save } = require('./common.cjs')
const { fileURLToPath } = require('node:url')
const { createHash } = require('node:crypto')
const mediaDir = process.env.V10_DOWNLOADS
exercise(async (p, base, file) => {
  const info = { file: path.basename(file) }
  const press = (key) => p.keyboard.press(key)
  const jump = (hash) =>
    p.evaluate((hash) => {
      const a = document.createElement('a')
      a.href = '#' + hash
      document.body.append(a)
      a.click()
      a.remove()
    }, hash)
  const on = (hash) => p.waitForFunction((hash) => location.hash === '#' + hash, hash)
  const attr = (s, k) => p.getAttribute(s, k)
  const at = async (hash) => assert.equal(new URL(p.url()).hash, '#' + hash)
  const waitMovie = () =>
    p.waitForFunction(() => {
      const v = document.querySelector('#player')
      return !v.seeking && v.readyState >= 2 && v.textTracks[0]?.cues?.length > 0
    })
  const video = () =>
    p.$eval('#player', (v) => ({
      paused: v.paused,
      duration: v.duration,
      at: v.currentTime,
      speed: v.playbackRate,
      cc: v.textTracks[0]?.mode,
      lines: v.textTracks[0]?.cues?.length,
    }))
  const closeTo = (a, b, t = 0.07) => assert.ok(Math.abs(a - b) <= t, JSON.stringify({ a, b, t }))
  const frame = () =>
    p.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
  await p.addInitScript(() =>
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async (t) => (window.lastText = t) },
    }),
  )
  console.log('Checking', info.file)
  await p.goto(base)
  const { steps, films, pdf, manualPdf } = await p.$eval('#guide', (e) => {
    const { steps, films, pdf, manualPdf } = JSON.parse(e.textContent)
    for (const item of Object.values(films)) {
      delete item.poster
      delete item.subs
      delete item.captions
    }
    return { steps, films, pdf, manualPdf }
  })
  const first = steps[0].id,
    next = steps[1].id,
    boundary = films.full.times[steps[1].scene]
  assert.ok(boundary > 2)
  await p.click('#switch-example')
  assert.ok(await p.isVisible('[data-screen="incident"]'))
  await p.click('[data-screen="incident"]')
  assert.ok(await p.isVisible('#viewer'))
  assert.ok(!(await p.isVisible('#img-count')))
  await press('Escape')
  const firstMode = await p.$eval('html', (e) => e.classList.contains('dark'))
  const screens = () => p.$$eval('.example-screen', (images) => images.map((i) => i.getAttribute('src')))
  const lightScreens = await screens()
  assert.equal(lightScreens.length, 4)
  assert.equal(firstMode, false)
  assert.equal(await attr('#theme', 'aria-label'), 'Use dark theme')
  assert.equal(await p.textContent('#theme-menu'), 'Use dark theme')
  await p.click('#theme')
  assert.notEqual(await p.$eval('html', (e) => e.classList.contains('dark')), firstMode)
  assert.equal(await attr('#theme', 'aria-label'), 'Use light theme')
  assert.equal(await p.textContent('#theme-menu'), 'Use light theme')
  assert.deepEqual(await screens(), await p.$$eval('.example-screen', (images) => images.map((i) => i.dataset.dark)))
  assert.notDeepEqual(await screens(), lightScreens)
  await p.evaluate(() =>
    Promise.all(
      [...document.querySelectorAll('.example-screen')].map((img) => {
        img.loading = 'eager'
        return img.decode()
      }),
    ),
  )
  await p.click('#theme')
  assert.equal(await p.$eval('html', (e) => e.classList.contains('dark')), firstMode)
  assert.deepEqual(await screens(), lightScreens)
  await p.click('.featured a[href="#manual/dude-import"]')
  await on('manual/dude-import')
  assert.ok(await p.isVisible('.catalog a[aria-current="page"][href="#manual/dude-import"]'))
  await p.goBack()
  assert.ok(await p.isVisible('#home h1'))
  await p.goForward()
  await on('manual/dude-import')
  assert.ok(await p.isVisible('#topic-dude-import h1'))
  const conversions = await p
    .locator('#topic-dude-import .prose > ol > li:nth-child(2) summary')
    .allTextContents()
  assert.ok(
    conversions.some((t) => /convert/i.test(t)),
    'Dude step 2 must include local conversion',
  )
  assert.equal(await p.locator('#topic-unifi .prose > ol > li:nth-child(2) details').count(), 2)
  assert.equal(await p.locator('#topic-channels .prose > ol > li:nth-child(2) details').count(), 2)
  assert.equal(await p.locator('#topic-syslog .prose > ol > li:nth-child(3) details').count(), 1)
  assert.equal(await p.locator('#topic-flow-setup .prose > ol > li:nth-child(3) details').count(), 1)
  const catalog = await p.evaluate(() => {
    const pages = (sel) => Array.from(document.querySelectorAll(sel), (a) => a.hash).sort()
    return {
      topics: [...document.querySelectorAll('#reference [data-ref]')]
        .map((x) => '#manual/' + x.dataset.ref)
        .sort(),
      shelf: pages('[data-shelf-id] a'),
      side: pages('.catalog details a'),
    }
  })
  assert.deepEqual(catalog.topics, catalog.shelf)
  assert.deepEqual(catalog.topics, catalog.side)
  info.topics = catalog.topics.length
  info.queries = []
  for (const [phrase, key] of [
    ['Dude map import', 'dude-import'],
    ['UniFi', 'unifi'],
    ['syslog', 'syslog'],
    ['traffic flows', 'flow-setup'],
    ['alerts', 'alerts'],
    ['Harbor lab check', 'syslog'],
  ]) {
    await press(info.queries.length % 2 === 0 ? '/' : 'Control+k')
    await p.fill('#query', phrase)
    const dest = await p.$$eval('.results a', (links) => links.map((a) => a.hash))
    assert.equal(dest[0], '#manual/' + key, JSON.stringify([phrase, dest.slice(0, 3)]))
    await press('ArrowDown')
    await press('Enter')
    await on('manual/' + key)
    assert.ok(await p.isVisible('#topic-' + key + ' h1'))
    info.queries.push([phrase, dest[0]])
  }
  assert.ok(await p.locator('#topic-syslog details[open]').filter({ hasText: 'Harbor lab check' }).count())
  await p.click('#search')
  await p.fill('#query', 'no_such_task_z8tc5')
  assert.equal(await p.locator('.results a').count(), 0)
  await press('Escape')
  await frame()
  console.log('Directory, links, history and local search passed')
  const systems = await p.$$eval('#reference .walkthrough', (gs) =>
    gs.map((g) => [g.closest('article').dataset.ref, g.querySelectorAll('figure').length]),
  )
  info.walkthroughs = systems
  info.captures = systems.reduce((n, [, ct]) => n + ct, 0)
  assert.ok(systems.length)
  for (const width of [1440, 390, 320]) {
    await p.setViewportSize({ width, height: width < 700 ? 740 : 860 })
    for (const [id, count] of systems) {
      await jump('manual/' + id)
      const images = '#topic-' + id + ' .walkthrough'
      const photo = images + ' figure:not([hidden]) .shot'
      await p.evaluate(() => document.fonts.ready)
      await p
        .locator(images)
        .first()
        .evaluate((el) => {
          const d = el.closest('details')
          if (d) d.open = true
        })
      const dimensions = () =>
        p.$eval(images, (el) => {
          const { x, y, width, height } = el.getBoundingClientRect()
          return [x, y + scrollY, width, height]
        })
      const state = await dimensions()
      for (let i = 0; i < count; i++) {
        if (i) await p.click(images + ' .shots button:last-child')
        const dims = await dimensions()
        assert.deepEqual(dims, state, 'Unstable gallery ' + [width, id, i, state, dims])
        const desc = await p.$eval(photo + ' img', async (i) => {
          await i.decode()
          return i.alt
        })
        assert.ok(desc)
        if (i === 0 && width === 1440) {
          await p.click(photo)
          assert.equal(await p.textContent('#zoom-title'), desc)
          await p.click('#size')
          assert.ok(await p.isVisible('#pan.actual'))
          await p.click('#size')
          if (count > 1) {
            await press('ArrowRight')
            assert.equal(await p.textContent('#img-count'), '2 of ' + count)
            await press('ArrowLeft')
          }
          await press('Escape')
          await frame()
        }
      }
      for (let n = count - 1; n > 0; n--) await p.click(images + ' .shots button:first-child')
    }
  }
  console.log(info.captures, 'capture and gallery checks passed in', systems.length, 'tasks')
  info.snippets = await p.evaluate(async () => {
    const mismatch = []
    const all = [...document.querySelectorAll('button.copy')]
    for (const b of all) {
      window.lastText = null
      await b.onclick()
      const expected = b.closest('.snippet').querySelector('code').textContent
      if (!expected.trim() || window.lastText !== expected || !b.classList.contains('ok'))
        mismatch.push(b.title)
    }
    return { total: all.length, mismatch }
  })
  assert.deepEqual(info.snippets.mismatch, [])
  assert.ok(info.snippets.total > 0)
  assert.equal(await p.locator('.sample .copy').count(), 0)
  await p.setViewportSize({ width: 1440, height: 900 })
  await p.click('[data-place="guide"]')
  await at(first)
  await press('ArrowRight')
  await at(next)
  await press('ArrowLeft')
  await at(first)
  await p.click('#jump')
  assert.equal(await p.locator('.results a').count(), steps.length)
  assert.equal(await attr('.results [aria-current]', 'href'), '#' + first)
  await p.click('.results a[href="#router-access"]')
  await at('router-access')
  await p.click('#shot-next')
  await p.click('#zoom')
  const original = await p.textContent('#zoom-title')
  await p.click('#img-next')
  assert.notEqual(await p.textContent('#zoom-title'), original)
  const current = await p.textContent('#zoom-title')
  await press('Escape')
  await frame()
  assert.equal(await attr('#picture img', 'alt'), current)
  await jump(first)
  await p.click('#watch')
  await on('full/' + first)
  await waitMovie()
  await p.waitForFunction(() => !document.querySelector('#player').paused)
  await p.$eval('#player', (v) => {
    v.pause()
    v.currentTime = 1.6
  })
  await waitMovie()
  info.full = await video()
  closeTo(info.full.duration, films.full.duration, 0.22)
  assert.equal(info.full.cc, 'hidden')
  await p.click('#cc')
  assert.equal((await video()).cc, 'showing')
  await p.selectOption('#speed', '1.25')
  assert.equal((await video()).speed, 1.25)
  await p.click('#show-shot')
  await at(first)
  assert.match(await p.textContent('#watch span'), /Resume/)
  await p.click('#watch')
  await waitMovie()
  await p.$eval('#player', (v) => v.pause())
  closeTo((await video()).at, 1.6, 0.4)
  await p.check('#pause')
  await p.$eval(
    '#player',
    (v, b) => {
      v.currentTime = b - 0.4
    },
    boundary,
  )
  await waitMovie()
  await p.$eval('#player', (v) => v.play())
  await p.waitForSelector('#held', { state: 'visible' })
  assert.equal((await video()).paused, true)
  closeTo((await video()).at, boundary, 0.14)
  await at('full/' + first)
  await p.click('#show-shot')
  await p.click('#watch')
  await waitMovie()
  await p.$eval('#player', (v) => v.pause())
  await on('full/' + next)
  closeTo((await video()).at, boundary, 0.35)
  await p.uncheck('#pause')
  await p.click('#movies')
  await p.click('#film-list .movie:last-child button')
  await waitMovie()
  info.router = await video()
  closeTo(info.router.duration, films.router.duration, 0.22)
  assert.equal(info.router.cc, 'showing')
  assert.equal(info.router.speed, 1.25)
  assert.ok(info.router.at < 1 && !info.router.paused)
  await p.click('#jump')
  await p.click('.results a[href="#router/paste"]')
  await waitMovie()
  await at('router/paste')
  const paste = films.router.times[steps.find((s) => s.id === 'paste').scene]
  closeTo((await video()).at, paste)
  await p.click('#replay')
  await waitMovie()
  assert.ok(!(await video()).paused)
  closeTo((await video()).at, paste, 0.5)
  await p.click('#movies')
  assert.ok((await video()).paused)
  console.log('Seeking, pause at step, resume, captions, playback and clip transitions passed')
  const expected = [
    ...Object.values(films).flatMap((f) => [f.name + '.mp4', f.name + '.srt']),
    pdf,
    manualPdf,
  ].filter(Boolean)
  info.downloads = await p.evaluate(async () => {
    const entries = []
    for (const a of document.querySelectorAll('#library .mp4,#library .srt,#library .pdf-download')) {
      a.addEventListener('click', (e) => e.preventDefault(), { once: true })
      a.click()
      if (a.protocol === 'file:') {
        entries.push({ file: decodeURIComponent(a.pathname.split('/').at(-1)), url: a.href })
      } else {
        if (!['blob:', 'data:'].includes(a.protocol)) throw new Error('Not offline')
        const d = await (await fetch(a.href)).arrayBuffer()
        const h = await crypto.subtle.digest('SHA-256', d)
        entries.push({
          file: a.download,
          bytes: d.byteLength,
          digest: [...new Uint8Array(h)].map((v) => v.toString(16).padStart(2, '0')).join(''),
        })
      }
    }
    return entries
  })
  assert.deepEqual(
    info.downloads.map((d) => d.file),
    expected,
  )
  for (const d of info.downloads) {
    assert.match(d.file, /^TOD-V10-/)
    const source = d.url
      ? fileURLToPath(d.url)
      : path.resolve(mediaDir || path.dirname(file), d.file.endsWith('.pdf') ? '' : 'media', d.file)
    delete d.url
    const data = fs.readFileSync(source)
    assert.ok(data.length)
    if (d.digest) assert.equal(createHash('sha256').update(data).digest('hex'), d.digest)
    d.bytes = data.length
  }
  await p.goto(base + '#full/paste')
  await waitMovie()
  assert.ok((await video()).paused)
  closeTo((await video()).at, films.full.times[steps.find((s) => s.id === 'paste').scene])
  await p.setViewportSize({ width: 390, height: 844 })
  await p.click('#menu')
  await p.click('#navigation a[href="#manual"]')
  await on('manual')
  await p.click('[data-shelf="network"]')
  await p.click('[data-shelf-id="network"] a[href="#manual/dude-import"]')
  await on('manual/dude-import')
  save('interaction-' + path.basename(file), info)
  console.log(
    info.downloads.length,
    'downloads match. Reopened correct step. Mobile menu and task picker passed',
  )
}).catch((e) => {
  console.error(e.stack.slice(0, 900))
  process.exitCode = 1
})
