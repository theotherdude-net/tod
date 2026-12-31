'use strict'
const { fs, path, boot } = require('../site/tests/common.cjs')
const { pathToFileURL } = require('node:url')
const { execFileSync } = require('node:child_process')
const { build } = require('./lesson.cjs')
const assert = require('node:assert/strict')
process.umask(0o077)
const [target = 'print/proof/TOD-V10-Installation-Guide.pdf', ...opts] = process.argv.slice(2)
assert.equal(
  path.extname(target).toLowerCase(),
  '.pdf',
  'Usage from docs/guide: node print/install.cjs [linked-guide.pdf]',
)
assert(opts.every((o) => o === '--proof-only'))
const file = path.resolve(target)
const dirs = ['print/proof', 'print/qa']
for (const d of dirs) fs.mkdirSync(d, { recursive: true })
const write = (base, obj) =>
  fs.writeFileSync('print/qa/' + base + '.json', JSON.stringify(obj, null, 2) + '\n')
const proof = 'print/qa/install.html',
  pdf = 'print/qa/candidate.pdf'
const py = process.env.PDF_PYTHON || 'python3'
async function layout() {
  const all = (q, el = document) => Array.from(el.querySelectorAll(q))
  const one = (q, el = document) => el.querySelector(q)
  const captions = all('img')
  await Promise.all(captions.map((el) => el.decode()))
  await Promise.all(
    [
      "400 12pt 'IBM Plex Sans'",
      "500 12pt 'IBM Plex Sans'",
      "600 20pt 'IBM Plex Sans'",
      "400 9pt 'IBM Plex Mono'",
      "500 9pt 'IBM Plex Mono'",
    ].map(async (s) => {
      if (!(await document.fonts.load(s)).length) throw Error('Missing ' + s)
    }),
  )
  await document.fonts.ready
  const fits = [],
    faults = []
  const links = all('a')
  for (const a of links) {
    const u = a.getAttribute('href')
    if (!u.startsWith('https://') && (!u.startsWith('#sheet-') || !document.getElementById(u.slice(1))))
      faults.push(['Missing target', u])
  }
  if (/\brc[.\s_-]*\d+|\brelease candidate|\/Users\/|\.phase0\/|10\.0\.0-RC/i.test(document.body.textContent))
    faults.push('Build-specific text')
  const pages = all('.leaf')
  for (const [i, leaf] of pages.entries()) {
    const id = leaf.id.slice(6),
      area = one('.copy-area', leaf),
      story = area.lastElementChild,
      imgs = all('img', area)
    const room = () => area.getBoundingClientRect().bottom - story.getBoundingClientRect().bottom
    const apply = (level, cap) => {
      for (const [n, name] of ['trim', 'neat', 'close'].entries())
        leaf.classList.toggle(name, level === n + 1)
      leaf.style.setProperty('--limit', Math.floor(cap) + 'px')
    }
    const candidates = []
    if (i) {
      const ideal = imgs.map((img) =>
        Math.min(
          area.clientWidth,
          img.closest('.duo') ? (area.clientWidth - 17) / 2 : Infinity,
          img.naturalWidth / 1.7,
        ),
      )
      for (let level = 0; level < 4; level++) {
        let lo = 8,
          hi = 700
        apply(level, lo)
        if (room() < 5) continue
        while (hi - lo > 1) {
          const mid = Math.floor((lo + hi) / 2)
          apply(level, mid)
          if (room() >= 5) lo = mid
          else hi = mid
        }
        apply(level, lo)
        const ratios = imgs.map((img, j) => Math.min(1, img.width / ideal[j]))
        const min = Math.min(1, ...ratios),
          mean = ratios.length ? ratios.reduce((x, y) => x + y) / ratios.length : 1
        const score = 0.6 * min + 0.4 * mean - [0, 0.035, 0.09, 0.16][level]
        candidates.push({ level, cap: lo, score })
        if (min > 0.98) break
      }
      candidates.sort((a, b) => b.score - a.score)
      if (candidates.length) apply(candidates[0].level, candidates[0].cap)
      else faults.push([id, 'No space for text'])
    }
    const extent = area.getBoundingClientRect()
    const extras = []
    for (const el of all('li,p,header,footer,aside,code,h1,h2,article,a,figure,img,figcaption,pre', leaf)) {
      const r = el.getBoundingClientRect()
      if (
        r.left < extent.left - 2 ||
        r.right > extent.right + 2 ||
        (el.clientWidth && el.scrollWidth - el.clientWidth > 2)
      ) {
        extras.push([
          el.tagName,
          el.innerText?.slice(0, 38),
          Math.round(r.left),
          Math.round(r.right),
          el.scrollWidth - el.clientWidth,
        ])
      }
    }
    if (extras.length) faults.push([id, 'overflow', extras.slice(0, 4)])
    if (room() < -1 || area.scrollHeight - area.clientHeight > 1)
      faults.push([id, 'vertical overflow', room()])
    const footer = one('footer', leaf)
    if (footer.getBoundingClientRect().top <= extent.bottom) faults.push([id, 'footer overlap'])
    const measured = imgs.map((img) => {
      if (
        !img.complete ||
        !img.alt ||
        !img.naturalWidth ||
        Math.abs(img.width / img.height - img.naturalWidth / img.naturalHeight) > 0.065
      )
        faults.push([id, 'Image', img.alt])
      const item = {
        key: img.closest('figure').dataset.figure,
        width: img.width,
        height: img.height,
        ppi: Math.round((96 * img.naturalWidth) / img.width),
      }
      if (item.width < 170 || item.ppi < 105) faults.push([id, 'Small or soft image', item])
      return item
    })
    const codes = all('pre code', leaf).map((e) => ({
      size: +(parseFloat(getComputedStyle(e).fontSize) * 0.75).toFixed(2),
      len: Math.max(...e.textContent.split('\n').map((t) => t.length)),
    }))
    const controls = all('a', leaf).map((a) => ({ title: a.innerText, href: a.getAttribute('href') }))
    fits.push({
      page: i + 1,
      id,
      level: candidates[0]?.level || 0,
      remaining: Math.round(room()),
      size: +(parseFloat(getComputedStyle(area).fontSize) * 0.75).toFixed(2),
      images: measured,
      codes,
      controls,
      text: leaf.innerText,
    })
  }
  return { fits, faults, anchors: links.length }
}
async function main() {
  const { spec, html } = build()
  write('plan', spec)
  fs.writeFileSync(proof, html)
  const b = await boot()
  const issues = []
  let audit
  try {
    const p = await b.newPage({ viewport: { width: 1180, height: 1150 }, serviceWorkers: 'block' })
    await p.route(/^https?:/, (r) => {
      issues.push('External request blocked')
      return r.abort()
    })
    p.on('pageerror', (e) => issues.push(e.message.slice(0, 90)))
    p.on('console', (m) => {
      if (m.type() === 'error') issues.push(m.text().slice(0, 90))
    })
    await p.emulateMedia({ media: 'print' })
    await p.goto(pathToFileURL(path.resolve(proof)).href, { waitUntil: 'load' })
    audit = await p.evaluate(layout)
    write('layout', audit)
    console.log(
      'Computed',
      audit.fits.length,
      'pages for',
      spec.chapters.length,
      'chapters,',
      spec.steps.length,
      'tasks and',
      spec.figures.length,
      'figures.',
      audit.anchors,
      'links.',
    )
    if (audit.faults.length) console.log(JSON.stringify(audit.faults).slice(0, 1200))
    assert.deepEqual(issues, [])
    if (audit.faults.length && !opts.includes('--proof-only'))
      throw Error('Review print/qa/layout.json before export')
    fs.writeFileSync(proof, await p.content())
    const data = await p.pdf({
      path: pdf,
      preferCSSPageSize: true,
      printBackground: true,
      tagged: true,
      outline: true,
    })
    console.log('Local PDF proof', data.length, 'bytes.')
    await p.close()
  } finally {
    await b.close()
  }
  if (opts.includes('--proof-only')) return
  execFileSync(py, ['-B', 'print/verify.py', pdf], { stdio: 'inherit' })
  if (path.resolve(pdf) !== file) {
    assert(fs.statSync(path.dirname(file)).isDirectory(), 'Output parent missing')
    const pending = file + '.pending'
    fs.copyFileSync(pdf, pending, fs.constants.COPYFILE_EXCL)
    fs.renameSync(pending, file)
  }
  console.log('Verified ' + path.basename(file))
}
main()
  .then(() => process.exit(0))
  .catch((e) => {
    console.error(e.stack.slice(0, 930))
    process.exit(1)
  })
