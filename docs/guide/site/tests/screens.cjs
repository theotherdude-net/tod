const { exercise, path, out } = require('./common.cjs')
const frames = (process.env.FRAMES || '1440x900 390x844 844x390').split(' ')
const pages = (process.env.PAGES || 'home manual goal full/goal manual/licensing').split(' ')
exercise(async (p, base, file) => {
  await p.goto(base)
  await p.evaluate(() => document.fonts.ready)
  for (const measure of frames) {
    const [width, height, root = 16] = measure.split('x').map(Number)
    await p.setViewportSize({ width, height })
    await p.evaluate((size) => (document.documentElement.style.fontSize = size + 'px'), root)
    for (const page of pages) {
      await p.evaluate((page) => {
        const el = document.createElement('a')
        el.href = '#' + page
        document.body.append(el)
        el.click()
        el.remove()
      }, page)
      await p.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
      if (page.startsWith('full/'))
        await p.waitForFunction(() => document.querySelector('video').readyState >= 2)
      const at = path.join(out, measure + '-' + page.replaceAll('/', '-') + '.png')
      await p.screenshot({ path: at, animations: 'disabled' })
      console.log(path.basename(at))
    }
  }
}).catch((e) => {
  console.error(e.stack.slice(0, 850))
  process.exitCode = 1
})
