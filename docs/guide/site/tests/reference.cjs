const { exercise, path, save, assert } = require('./common.cjs')
const widths = [320, 360, 390, 430, 568, 680, 720, 768, 816, 891, 970, 1024, 1180, 1366, 1440]
exercise(async (p, base, file) => {
  await p.goto(base, { waitUntil: 'load' })
  const info = await p.evaluate(async () => {
    const all = (q) => [...document.querySelectorAll(q)]
    const nodes = all('#reference article')
    const shelves = all('[data-shelf]').map((x) => x.dataset.shelf)
    const ids = all('[id]').map((x) => x.id)
    const duplicates = ids.filter((v, i) => ids.indexOf(v) !== i)
    const tasks = nodes.map((n) => n.dataset.ref)
    const { steps } = JSON.parse(document.querySelector('#guide').textContent)
    const keys = new Set(['reading', 'home', 'install', 'manual', ...steps.flatMap((s) => [s.id, s.group])])
    const links = all('a[href^="#"]').filter((a) => a.hash)
    const missing = links
      .map((a) => a.hash.slice(1))
      .filter((q) => {
        const [k, name] = q.split('/')
        if (k === 'manual' && name) return !tasks.includes(name)
        return !keys.has(name && ['router', 'full'].includes(k) ? name : k)
      })
    const unlabeled = all('button')
      .filter((b) => !b.getAttribute('aria-label') && !b.textContent.trim() && !b.title && b.id !== 'jump')
      .map((x) => x.id)
    const visible = [
      ...all('main,header,footer,title,dialog').map((x) => x.textContent),
      ...all('[alt],[title]').map((x) => x.title || x.alt),
    ]
    const stale = visible.flatMap(
      (v) =>
        v.match(/.{0,30}(?:\brc[.\s_-]*\d+|release candidate|10\.0\.0|\.phase0\/|\/Users\/).{0,24}/gi) || [],
    )
    const imgs = all('img[src]')
    for (const i of imgs) i.loading = 'eager'
    await Promise.all(imgs.map((i) => i.decode()))
    await document.fonts.ready
    return { tasks, shelves, duplicates, missing, stale, unlabeled, images: imgs.length, links: links.length }
  })
  for (const k of ['duplicates', 'missing', 'stale', 'unlabeled']) assert.deepEqual(info[k], [], k)
  const failures = []
  let seen = 0
  for (const width of widths) {
    await p.setViewportSize({ width, height: width < 720 ? 750 : 820 })
    for (const scale of [1, 1.25]) {
      const audit = await p.evaluate(
        ({ tasks, shelves, scale }) => {
          const q = (s) => document.querySelector(s)
          const results = []
          const inspect = (id, shelf = '') => {
            const task = id || shelf
            const a = document.createElement('a')
            a.href = id ? '#manual/' + id : '#home'
            document.body.append(a)
            a.click()
            a.remove()
            if (shelf) {
              const b = q('[data-shelf="' + shelf + '"]')
              if (!b.offsetWidth || (innerWidth <= 920 && b.offsetHeight < 44))
                results.push([shelf, 'missing or undersized section button'])
              b.click()
              if (
                !q('[data-shelf-id="' + shelf + '"] a')?.offsetWidth ||
                document.querySelectorAll('[data-shelf][aria-pressed="true"]').length !== 1 ||
                document.querySelectorAll('[data-shelf-id]:not([hidden])').length !== 1 ||
                b.getAttribute('aria-pressed') !== 'true'
              )
                results.push([shelf, 'wrong shelf'])
            }
            if (id) {
              if (q('#reference article.current')?.dataset.ref !== task) results.push([task, 'wrong page'])
              for (const detail of document.querySelectorAll('#reference article.current details'))
                detail.open = true
            }
            const root = document.documentElement
            if (root.scrollWidth > innerWidth)
              results.push([task, 'width exceeds screen', root.scrollWidth - innerWidth])
            const bad = []
            for (const n of (id ? q('#reference article.current') : q('#welcome')).querySelectorAll(
              'a,button,span,li,summary,pre,h1,h2,h3,td,th,.table,figure,.notice,p,code',
            )) {
              const rect = n.getBoundingClientRect()
              if (!rect.width || !rect.height) continue
              const spill = n.clientWidth && n.scrollWidth > n.clientWidth + 3
              if (rect.left < -1 || rect.right > innerWidth + 1 || spill)
                bad.push([
                  n.tagName,
                  n.id,
                  n.textContent.trim().slice(0, 30),
                  n.scrollWidth - n.clientWidth,
                  Math.round(rect.left),
                  Math.round(rect.right),
                ])
            }
            if (bad.length) results.push([task, 'overflow', bad.slice(0, 3)])
            for (const el of document.querySelectorAll('.topbar button,.topbar a')) {
              const r = el.getBoundingClientRect()
              if (!r.width || !r.height) continue
              const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)
              if (!el.contains(hit)) results.push([task, 'covered', el.id, el.textContent.trim()])
            }
          }
          document.documentElement.style.fontSize = scale * 16 + 'px'
          for (const shelf of shelves) inspect('', shelf)
          for (const id of tasks) inspect(id)
          return results
        },
        { tasks: info.tasks, shelves: info.shelves, scale },
      )
      seen += info.tasks.length + info.shelves.length
      if (audit.length) failures.push({ width, scale, audit })
    }
  }
  save('reference-' + path.basename(file), { info, seen, failures })
  console.log(
    'pages',
    seen,
    'widths',
    widths.length,
    'topics',
    info.tasks.length,
    'internal links',
    info.links,
    'images',
    info.images,
    'issues',
    failures.length,
  )
  for (const failure of failures.slice(0, 4))
    console.log(JSON.stringify({ ...failure, audit: failure.audit.slice(0, 3) }).slice(0, 450))
  assert.equal(failures.length, 0)
}).catch((e) => {
  console.error(e.stack.slice(0, 800))
  process.exitCode = 1
})
