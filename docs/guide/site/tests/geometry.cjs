const { exercise, assert, save, path } = require('./common.cjs')
const prior = process.env.V10_BASELINE
const windows = prior
  ? [
      [1440, 900],
      [1024, 768],
      [768, 920],
      [390, 844],
      [844, 390],
    ]
  : [
      [1920, 1080],
      [1440, 900],
      [1366, 768],
      [1200, 624],
      [1080, 680],
      [1024, 768],
      [960, 768],
      [880, 620],
      [844, 390],
      [820, 1180],
      [816, 720],
      [812, 375],
      [768, 1024],
      [690, 768],
      [670, 800],
      [620, 660],
      [568, 320],
      [480, 360],
      [440, 360],
      [400, 320],
      [440, 910],
      [430, 900],
      [415, 735],
      [393, 852],
      [390, 844],
      [375, 667],
      [360, 780],
      [350, 660],
      [320, 568],
    ]
exercise(async (p, base, file) => {
  await p.goto(base)
  const heading = p.locator('#home h1')
  await p.evaluate(() => document.fonts.ready)
  for (const [width, height] of windows) {
    await p.setViewportSize({ width, height })
    const lines = await heading.evaluate((el) =>
      Math.round(el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight)),
    )
    assert.ok(lines > 0 && lines <= 2, `Homepage title spans ${lines} lines at ${width}px`)
  }
  await p.goto(base + '#full/goal')
  await p.evaluate(() => document.fonts.ready)
  const stats = []
  const parts = await p.evaluate(() =>
    JSON.parse(document.querySelector('#guide').textContent).steps.map((s) => s.id),
  )
  const data = prior ? parts.filter((_, i) => [0, 2, 7, 15, 22, 29, parts.length - 1].includes(i)) : parts
  for (const [width, height] of windows) {
    await p.setViewportSize({ width, height })
    await p.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    for (const scale of prior ? [1] : [1, 1.25]) {
      const report = await p.evaluate(
        ({ data, scale }) => {
          document.documentElement.style.fontSize = scale * 16 + 'px'
          const checks = []
          const inspect = (id, clip) => {
            const el = document.createElement('a')
            el.href = '#' + (clip ? 'full/' : '') + id
            document.body.append(el)
            el.click()
            el.remove()
            const q = (s) => document.querySelector(s)
            const player = q('#player')
            const shot = q('#picture') || q('article.current .shot')
            const rect = (clip ? player : shot).getBoundingClientRect()
            const active = q('article.current')?.id
            const overflow = document.documentElement.scrollWidth - innerWidth
            const rise = document.documentElement.scrollHeight - innerHeight
            const cliplist = []
            for (const n of document.querySelectorAll(
              '.topbar *,.deck *,.pager *,article.current *,.media-bar *,.video-tools *,#master *',
            )) {
              if (n.matches('script,svg,use,svg *,option,img,[hidden],.sr') || n.closest('[hidden],.sr'))
                continue
              const r = n.getBoundingClientRect()
              if (!r.width || !r.height) continue
              const bad = r.left < -1 || r.right > innerWidth + 1
              const spill =
                n.clientWidth > 0 &&
                n.scrollWidth > n.clientWidth + 2 &&
                getComputedStyle(n).overflowX === 'visible'
              if (bad || spill) cliplist.push(n.tagName.toLowerCase() + '#' + n.id + '.' + n.className)
            }
            const box = ['left', 'top', 'width', 'height'].map((k) => +rect[k].toFixed(2))
            const overhang = +(rect.bottom - innerHeight).toFixed(2)
            checks.push({
              id,
              clip,
              active,
              box,
              overflow,
              rise,
              overhang,
              scroll: scrollY,
              cliplist: [...new Set(cliplist)],
            })
          }
          for (const id of data) {
            inspect(id, true)
            inspect(id, false)
          }
          return checks
        },
        { data, scale },
      )
      const boxes = [...new Set(report.map((s) => s.box.toString()))]
      const wrong = report.filter(
        (s) =>
          s.active !== s.id ||
          s.overflow > 0 ||
          s.rise > 0 ||
          s.overhang > 0 ||
          s.box[2] < 100 ||
          s.box[3] < 60 ||
          s.scroll !== 0 ||
          s.cliplist.length,
      )
      const item = {
        width,
        height,
        scale,
        boxes: boxes.length,
        range: [0, 1, 2, 3].map((dim) =>
          Math.round(Math.max(...report.map((r) => r.box[dim])) - Math.min(...report.map((r) => r.box[dim]))),
        ),
        screens: report.length,
        failed: wrong.length,
        example: wrong[0],
      }
      if (prior) item.samples = report
      stats.push(item)
      if (item.boxes !== 1 || wrong.length)
        console.log(
          'review',
          width,
          height,
          scale,
          boxes.length,
          'boxes',
          item.range,
          'errors',
          wrong.length,
          JSON.stringify(wrong[0] || {}).slice(0, 170),
        )
    }
  }
  save((prior ? 'before-' : 'geometry-') + path.basename(file), stats)
  const errors = stats.filter((x) => x.failed || x.boxes !== 1)
  console.log(
    path.basename(file),
    stats.reduce((t, r) => t + r.screens, 0),
    'states',
    stats.length,
    'view/scale combinations,',
    errors.length,
    'with a failure or unexpected geometry shift',
  )
  assert.equal(
    errors.length,
    0,
    'Media panel must keep its rendered bounds throughout all step and mode changes',
  )
}).catch((e) => {
  console.error(e.stack.slice(0, 850))
  process.exitCode = 1
})
