// Exercise the phone reader as a visitor, including its real tap targets and browser history.
const { boot, args, url, assert, path } = require('./common.cjs')

async function check(browser, file, width, height) {
  const phone = width <= 720
  const context = await browser.newContext({
    viewport: { width, height },
    isMobile: phone,
    hasTouch: phone,
    offline: true,
    reducedMotion: 'reduce',
  })
  try {
    const p = await context.newPage()
    const errors = []
    p.setDefaultTimeout(5000)
    p.on('pageerror', (e) => errors.push(e.message))
    const base = url(file)
    const go = async (id) => {
      await p.goto(base + '#' + id)
      await p.locator(id.startsWith('manual/') ? '#topic-' + id.slice(7) : '#' + id).waitFor()
    }
    await go('home')
    await p.evaluate(() => document.fonts.ready)
    const manual = p.locator('.topbar a[href="#manual"]')
    assert(await manual.isVisible(), 'Manual needs a direct link on the phone')
    if (!phone) {
      await go('manual/credentials')
      assert.equal(await p.locator('#topic-credentials details[open]').count(), 0)
      await go('manual/licensing')
      assert.equal(await p.locator('#topic-licensing details[open]').count(), 0)
      assert.equal(await p.locator('#topic-details').isVisible(), false)
      return
    }
    await p.evaluate(() => {
      document.documentElement.style.fontSize = '150%'
    })
    const brand = await p.locator('.brand small').boundingBox()
    if (brand) assert(brand.x + brand.width <= (await manual.boundingBox()).x, 'Text overlaps Manual')
    await p.evaluate(() => {
      document.documentElement.style.fontSize = ''
    })
    await manual.tap()
    await p.waitForURL(base + '#manual')
    const sections = p.locator('.chooser [data-shelf]:visible')
    assert.equal(await sections.count(), 8)
    for (const b of await sections.all()) {
      const box = await b.boundingBox()
      assert(box.width >= 44 && box.height >= 44 && box.y + box.height <= height, JSON.stringify(box))
    }
    await p.locator('[data-shelf="network"]').tap()
    const target = p.locator('[data-shelf-id="network"] a[href="#manual/remote-access"]')
    const visible = async (node) => {
      const box = await node.boundingBox()
      return box.y >= (await p.locator('.topbar').boundingBox()).height && box.y + box.height <= height
    }
    assert(await visible(target), 'Show the selected section on small screens')
    await target.tap()
    await p.locator('#topic-remote-access').waitFor()
    assert(
      await p
        .locator('#topic-remote-access .detail')
        .filter({ hasText: /trusted route to TCP 8291/ })
        .isVisible(),
    )
    await p.goBack()
    await p.locator('[data-shelf="network"][aria-pressed="true"]').waitFor()
    assert(await visible(target), 'Back must bring the previous topic link back into view')
    assert(await target.evaluate((el) => el === document.activeElement), 'Restore the previous manual link')
    const toggle = p.locator('#topic-details')
    await go('manual/quickstart')
    const bar = await p.locator('.article-bar').boundingBox()
    const header = await p.locator('.topbar').boundingBox()
    assert(bar.y >= header.height, 'Direct links must keep article controls in view')
    for (const [topic, answer] of [
      ['quickstart', 'Server requirements'],
      ['quickstart', 'Where do I get the files?'],
      ['licensing', 'Which license does my ISP or WISP need?'],
      ['licensing', 'Annual MSP pricing'],
      ['licensing', 'Commercial updates'],
      ['evaluate', 'Internet access and privacy'],
      ['phone', 'Add TOD to your home screen'],
      ['organizations', 'Manage customer sites'],
      ['collector', 'Add to an existing installation'],
      ['credentials', 'How do I create a key pair?'],
      ['credentials', 'Which file goes where?'],
      ['credentials', 'Should I use a fallback password?'],
      ['credentials', 'Change or remove a key'],
    ]) {
      await go('manual/' + topic)
      const body = p
        .locator('#topic-' + topic + ' details')
        .filter({ hasText: answer })
        .first()
      assert(await body.locator('.detail').first().isVisible(), topic + ' / ' + answer)
    }
    await go('manual/licensing')
    assert.equal(await toggle.getAttribute('aria-expanded'), 'false')
    assert.equal(await toggle.getAttribute('aria-controls'), 'topic-licensing')
    await toggle.tap()
    assert.equal(await p.locator('#topic-licensing details:not([open])').count(), 0)
    assert.equal(await toggle.getAttribute('aria-expanded'), 'true')
    await p.locator('#topic-licensing details summary').last().tap()
    await p.locator('#topic-details[aria-expanded="false"]').waitFor()
    await toggle.press('Enter')
    await toggle.press('Space')
    assert.equal(await p.locator('#topic-licensing details[open]').count(), 0)
    await go('manual/quickstart')
    assert.equal(await p.locator('#topic-quickstart details[open]').count(), 2)
    await go('manual/licensing')
    assert.equal(await p.locator('#topic-licensing details[open]').count(), 0, 'Keep reader choices')
    await go('manual/api-key-routes')
    assert.equal(await p.locator('.routes[open]').count(), 0, 'Keep the endpoint list folded')
    await go('manual/agent-install')
    assert.equal(await p.locator('#topic-agent-install details[open]').count(), 0)
    await go('manual/overview')
    assert.equal(await toggle.isVisible(), false)
    for (const step of [
      'goal',
      'gather',
      'site-name',
      'review-install',
      'readiness',
      'router-access',
      'review-block',
    ]) {
      await go(step)
      assert(
        await p
          .locator('#' + step + ' details[open] .detail')
          .first()
          .isVisible(),
        step,
      )
    }
    assert.deepEqual(errors, [])
    console.log(
      path.basename(file),
      width,
      'direct navigation, inline answers, details, keyboard and history passed',
    )
  } finally {
    await context.close()
  }
}

;(async () => {
  const browser = await boot()
  try {
    for (const file of args)
      for (const [w, h] of [
        [390, 844],
        [320, 640],
        [430, 932],
        [1440, 900],
      ])
        await check(browser, file, w, h)
  } finally {
    await browser.close()
  }
})().catch((e) => {
  console.error(e.stack.slice(0, 850))
  process.exitCode = 1
})
