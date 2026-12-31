// Print the product manual from the same local pages a reader gets in the website.
const { fs, path, url, assert, boot } = require('./tests/common.cjs')
const [file, pdf] = process.argv.slice(2)
assert.ok(file && pdf && /\.pdf$/.test(pdf), 'node site/print.cjs index.html TOD-V10-Product-Manual.pdf')
const logs = path.resolve(process.env.V10_PRINT_QA || path.join(__dirname, 'qa'))
fs.mkdirSync(logs, { recursive: true })
const style = fs.readFileSync(path.join(__dirname, 'print.css'), 'utf8')

async function prepare() {
  const $ = (q, el = document) => el.querySelector(q)
  const all = (q, el = document) => Array.from(el.querySelectorAll(q))
  const symbol = $('.symbols'),
    mark = $('.brand svg').cloneNode(true)
  const articles = all('#reference article')
  const reviewStep =
    JSON.parse($('#guide').textContent).steps.findIndex((step) => step.id === 'review-block') + 1
  if (!reviewStep) throw new Error('Review the RouterOS cross-reference')
  const shots = all('#reference img')
  for (const img of shots) img.loading = 'eager'
  await Promise.all(shots.map((img) => img.decode()))
  await Promise.all(
    [
      "400 12pt 'IBM Plex Sans'",
      "500 12pt 'IBM Plex Sans'",
      "600 20pt 'IBM Plex Sans'",
      "400 9pt 'IBM Plex Mono'",
    ].map((s) => document.fonts.load(s)),
  )
  const topics = articles.map((body) => ({
    id: body.dataset.ref,
    title: $('h1', body).textContent,
    group: body.dataset.group,
    body,
  }))
  const sample = $('.example-screen').cloneNode(true)
  document.body.replaceChildren(symbol)
  document.body.id = 'folio'
  document.documentElement.className = 'print-edition'
  document.documentElement.removeAttribute('data-page')
  document.title = 'The Other Dude V10 · Product manual'

  function make(tag, cls, txt = '') {
    const el = document.createElement(tag)
    el.className = cls
    el.textContent = txt
    return el
  }
  const pages = [],
    facing = []
  let currentIndex = 'contents'
  function page(id, kind, category = 'Product manual') {
    const sheet = make('section', 'leaf ' + kind)
    sheet.id = 'sheet-' + id
    const body = make('div', 'copy-area')
    const head = make('header', 'folio-head')
    const logo = make('div', 'wordmark', 'The Other Dude')
    logo.prepend(mark.cloneNode(true))
    logo.append(make('span', '', 'V10'))
    head.append(logo, make('span', '', category))
    const foot = make('footer', 'folio-foot')
    const ret = make('a', 'return', kind === 'index' ? 'Product manual' : 'Contents')
    ret.href = kind === 'index' ? '#sheet-cover' : '#sheet-' + currentIndex
    foot.append(ret, make('span', 'page-number', String(pages.length + 1)))
    sheet.append(head, body, foot)
    document.body.append(sheet)
    pages.push(sheet)
    return body
  }
  const cover = page('cover', 'cover', 'V10')
  $('.cover .folio-head > span').remove()
  const name = make('h1', '', 'Product manual')
  const lead = make('p', 'cover-line', 'Set up a network, investigate alerts and manage devices.')
  const figure = make('figure', '')
  figure.append(sample, make('figcaption', '', 'Sample network · Harbor Point'))
  cover.append(name, lead, figure)
  const related = make(
    'aside',
    'install-note',
    'For the Linux walkthrough and WinBox screenshots, open the V10 installation guide.',
  )
  cover.append(related)
  const starts = {}
  const directory = [
    {
      id: 'contents',
      topics: topics.filter((t) => !['Settings', 'Server', 'API'].includes(t.group)),
      next: 'Settings, server and API',
      target: 'contents-more',
    },
    {
      id: 'contents-more',
      topics: topics.filter((t) => ['Settings', 'Server', 'API'].includes(t.group)),
      next: 'First steps and daily work',
      target: 'contents',
    },
  ]
  for (const [i, c] of directory.entries()) {
    const contents = page(c.id, 'index')
    const header = make('div', 'matrix-top')
    const browse = make('a', 'across', c.next)
    browse.href = '#sheet-' + c.target
    header.append(make('h1', '', 'Contents'), browse)
    const columns = make('div', 'column-list')
    columns.append(make('div', ''), make('div', ''))
    contents.append(header, columns)
    c.columns = columns.children
  }
  const over = (area) => area.scrollHeight - area.clientHeight
  const fit = (area, classes = ['fit', 'tight', 'dense']) => {
    const sheet = area.parentElement
    sheet.classList.remove('fit', 'tight', 'dense')
    for (const cls of classes) {
      if (over(area) <= 0) return true
      sheet.classList.add(cls)
    }
    return over(area) <= 0
  }
  function continuation(area, id, label) {
    const f = $('footer', area.parentElement)
    const more = make('a', 'turn', label)
    more.href = '#sheet-' + id
    f.insertBefore(more, f.lastChild)
  }
  const continuedTitles = {
    licensing: ['Updates, annual plans and license keys'],
    phone: ['Show the code on your phone'],
    grants: ['Validate and apply the broker file', 'Review collector health'],
    incidents: ['Check the incident timeline'],
    'collector-settings': ['Choose the launch environment'],
    'logs-and-traps': ['Read a stored trap'],
    'dude-import': ['Preview the layout', 'Other formats and recovery'],
    'dude-monitoring': ['Review devices to add', 'Set up alerts from the map'],
    'remote-access': ['Inside a WinBox session'],
    'remote-agent': ['Install and pair on Linux', 'Windows and first contact'],
    'agent-build': ['Package the service installer', 'Test or share a build'],
    https: ['Configure and check the proxy'],
    'link-health': ['Interpret link measurements'],
    'traffic-flows': ['Read conversations and estimates'],
    maintenance: ['Review a planned window'],
    alerts: ['Review the rule before you rely on it', 'Resolve a notification problem'],
    channels: ['Confirm delivery'],
    unifi: ['Choose a connection type', 'Check access to the site'],
    'unifi-devices': ['Verify the linked device'],
    syslog: ['Check the logging rules', 'Verify delivery and troubleshoot', 'Check the generated commands'],
    traps: ['Review the trap command'],
    'flow-setup': ['Check the target and export status', 'Other exporters and recovery'],
    sender: ['Identify the right device'],
    'source-health': ['Check the listener and dropped records'],
    collector: ['Add to an existing installation', 'Troubleshoot collection'],
  }
  const routeUid = 'api-key-routes'
  for (const topic of topics) {
    const { body, id, title, group } = topic
    currentIndex = directory.find((c) => c.topics.includes(topic)).id
    starts[id] = String(pages.length + 1)
    if (id === routeUid) {
      const details = all('.routes', body)
      const methods = Object.fromEntries(details.map((d) => [$('summary code', d).textContent, all('li', d)]))
      const plan = [
        [['alerts:read'], ['alerts:write']],
        [['config:read'], ['config:write']],
        [['devices:read', 0, 30]],
        [
          ['devices:read', 30],
          ['devices:write', 0, 15],
        ],
        [['devices:write', 15], ['firmware:write'], ['flows:read'], ['logs:read'], ['msp:evidence']],
      ]
      let total = 0
      for (const [i, batch] of plan.entries()) {
        const holder = page(i ? id + '-' + i : id, 'matrix', group)
        const top = make('div', 'matrix-top')
        top.append(make('h1', '', 'API key permissions'), make('span', '', i + 1 + ' / ' + plan.length))
        holder.append(top)
        const next = plan[i + 1]?.[0][0]
        if (next) continuation(holder, id + '-' + (i + 1), 'Next · ' + next)
        else continuation(holder, 'api-keys', 'Create a key')
        if (!i) holder.append($('.prose > p', body).cloneNode(true))
        for (const [k, start, end] of batch) {
          const list = methods[k].slice(start, end)
          if (!list.length) throw new Error('Empty route group ' + k)
          const scope = make('h2', '', k)
          if (start || end)
            scope.append(
              make(
                'span',
                '',
                (start || 0) + 1 + ' to ' + (end || methods[k].length) + ' of ' + methods[k].length,
              ),
            )
          const ul = make('ul', 'matrix-list')
          ul.append(...list)
          total += list.length
          holder.append(scope, ul)
        }
      }
      if (total !== Object.values(methods).flat().length) throw new Error('Route row mismatch')
      continue
    }
    for (const pre of all('pre', body)) pre.textContent = pre.textContent.trim()
    const prose = $('.prose', body)
    for (const item of all('.copy,.site-only', body)) item.remove()
    const expanded = []
    for (const d of all('details', body)) {
      d.open = true
      const folded = make('section', 'expanded')
      folded.append(make('h2', '', $('summary', d).textContent), ...$('.detail', d).children)
      d.remove()
      expanded.push(folded)
    }
    for (const btn of all('button.shot', body)) btn.replaceWith($('img', btn))
    const pictures = all('.walkthrough figure', body)
    // Print the compact launch menu with the steps and the full desktop on the facing page.
    if (id === 'remote-access') pictures.reverse()
    pictures.forEach((f) => (f.hidden = false))
    const extra = pictures.slice(1)
    if (pictures.length) $('.walkthrough', body).replaceWith(pictures[0])
    $('.context', body)?.remove()
    body.removeAttribute('id')
    const section = body.dataset.section
    const context = section === group ? group : group + '  /  ' + section
    const area = page(id, extra.length ? 'task illustrated' : 'task', context)
    const nav = $('.related', body)
    if (nav) {
      $('h2', nav).textContent = 'See also'
      all('svg', nav).forEach((x) => x.remove())
      area.append(nav)
    }
    area.prepend(body)
    prose.append(...extra, ...expanded)
    if (fit(area, extra.length ? ['fit', 'tight'] : ['fit', 'tight', 'dense'])) continue
    for (const item of [...extra, ...expanded]) item.remove()
    fit(area)
    // Place the first relevant note beside the action when it fits without shrinking the screenshots.
    const alongside = {
      licensing: [0],
      alerts: [0],
      'flow-setup': [1, 2],
      syslog: [3],
      grants: [0],
      incidents: [0],
      'remote-access': [1],
      'agent-build': [0, 3],
      'collector-settings': [3],
    }
    const selected = (alongside[id] || []).map((index) => expanded[index])
    for (const note of selected) {
      if (!note) continue
      prose.append(note)
      if (fit(area, ['fit', 'tight'])) expanded.splice(expanded.indexOf(note), 1)
      else {
        note.remove()
        fit(area)
      }
    }
    // Keep each screenshot with the actions it illustrates. Start a new page at
    // the change of operating system or task, even when the next figure would fit.
    const order = [...extra, ...expanded]
    let breakBefore
    if (id === 'syslog' && extra.length === 3 && expanded.length === 3) {
      order.splice(0, 6, extra[0], expanded[0], expanded[2], extra[1], extra[2], expanded[1])
    } else if (id === 'dude-monitoring' && extra.length === 2 && expanded.length === 4) {
      order.splice(0, 6, extra[0], expanded[0], expanded[1], extra[1], expanded[2], expanded[3])
      breakBefore = extra[1]
    } else if (id === 'remote-agent' && extra.length === 2 && expanded.length === 6) {
      order.splice(0, 5, expanded[0], extra[0], expanded[2], expanded[1], extra[1])
      breakBefore = expanded[1]
    } else if (id === 'agent-build' && expanded.length === 5) {
      breakBefore = expanded[3]
    }
    let aid = id,
      prev = area,
      count = 0,
      part
    for (const piece of order) {
      if (part && piece !== breakBefore) {
        part.append(piece)
        if (fit(prev, ['fit', 'tight'])) continue
        piece.remove()
        fit(prev, ['fit', 'tight'])
      }
      aid = id + '-more-' + ++count
      const label = continuedTitles[id]?.[count - 1] || 'Examples and common questions'
      continuation(prev, aid, label)
      prev = page(aid, 'task continued', title)
      const short = make('article', '')
      part = make('div', 'prose')
      const h = make('h1', '', label)
      const back = make('a', 'back', 'Back to the task')
      back.href = '#sheet-' + id
      short.append(h, part)
      prev.append(short)
      $('.return', prev.parentElement).replaceWith(back)
      part.append(piece)
    }
  }
  // Keep complementary short tasks together. Both still get independent PDF destinations.
  const pairs = {
    'user-guide': 'release-notes',
    sites: 'wireless',
    audit: 'security',
    'fleet-health': 'capacity-forecast',
    credentials: 'snmp-templates',
  }
  for (let i = 3; i + 1 < pages.length; i++) {
    const one = pages[i],
      two = pages[i + 1]
    if (pairs[one.id.slice(6)] !== two.id.slice(6) || $('.turn,figure', one) || $('.turn,figure', two))
      continue
    const first = $('.copy-area', one),
      second = $('.copy-area', two)
    const parent = two.parentNode,
      before = two.nextSibling
    const prior = one.className
    const block = make('section', 'adjacent')
    two.remove()
    block.id = two.id
    block.append(...second.children)
    first.append(block)
    one.classList.add('paired')
    const combined = fit(first, ['fit', 'tight'])
    facing.push({
      id: one.id,
      gap: Math.round(first.getBoundingClientRect().bottom - block.getBoundingClientRect().bottom),
      spill: over(first),
    })
    if (combined && first.getBoundingClientRect().bottom - block.getBoundingClientRect().bottom > 20) {
      $('.folio-head > span', one).textContent = $('article', one).dataset.group
      pages.splice(i + 1, 1)
      continue
    }
    second.append(...block.children)
    block.remove()
    one.className = prior
    parent.insertBefore(two, before)
  }
  for (const [i, sheet] of pages.entries()) {
    $('.page-number', sheet).textContent = String(i + 1)
    for (const item of [sheet, ...all('.adjacent', sheet)]) {
      const uid = item.id.slice(6)
      if (uid in starts) starts[uid] = String(i + 1)
    }
  }
  for (const c of directory) {
    let group,
      prior = '',
      column = -1
    const half =
      c.id === 'contents-more'
        ? c.topics.filter((t) => t.group === 'Settings').length
        : Math.ceil(c.topics.length / 2)
    for (const [i, t] of c.topics.entries()) {
      const to = i < half ? 0 : 1
      if (t.group !== prior || column !== to) {
        column = to
        group = make('section', 'table-group')
        group.append(make('h2', '', t.group))
        c.columns[column].append(group)
        prior = t.group
      }
      const a = make('a', '')
      a.href = '#sheet-' + t.id
      a.append(make('span', '', t.title), make('b', '', starts[t.id]))
      group.append(a)
    }
  }
  for (const link of all('a')) {
    const href = link.getAttribute('href')
    if (href.startsWith('#manual/')) {
      const key = href.split('/')[1]
      if (!(key in starts)) throw new Error('Print link without topic ' + key)
      link.href = '#sheet-' + key
      if (link.closest('.related')) link.append(make('span', '', starts[key]))
    } else if (href === '#review-block')
      link.replaceWith(
        make('strong', '', link.textContent + ' (installation guide, step ' + reviewStep + ')'),
      )
    else if (['#paste', '#install'].includes(href)) link.replaceWith(make('strong', '', link.textContent))
    else if (href.startsWith('#sheet-')) {
      if (!document.getElementById(href.slice(1))) throw new Error('Missing anchor ' + href)
    } else if (!/^(https:\/\/|mailto:)/.test(href)) throw new Error('Unexpected href ' + href)
  }
  if (/\brc[.\s_-]*\d+|\brelease candidate|\/Users\/|\.phase0\//i.test(document.body.textContent))
    throw new Error('Build-specific print text')
  await Promise.all(all('img').map((img) => img.decode()))
  await document.fonts.ready
  const summary = []
  for (const [i, sheet] of pages.entries()) {
    const area = $('.copy-area', sheet)
    const spill = () => area.scrollHeight - area.clientHeight
    for (const compact of ['fit', 'tight', 'dense', 'compact-guide']) {
      if (spill() <= 0) break
      sheet.classList.add(compact)
    }
    const text = $('.adjacent', sheet) || $('article .prose', sheet) || area
    const end = (text.lastElementChild || text).getBoundingClientRect().bottom
    const over = all('p,h1,h2,td,li,.matrix-list code,.notice,span', sheet)
      .filter((x) => x.scrollWidth > x.clientWidth + 2 && x.clientWidth > 2)
      .map((x) => x.textContent.slice(0, 45))
    summary.push({
      n: i + 1,
      id: sheet.id,
      paired: all('.adjacent', sheet).map((el) => el.id),
      format: sheet.className,
      height: area.clientHeight,
      remaining: Math.round(area.getBoundingClientRect().bottom - end),
      spill: spill(),
      over,
    })
  }
  return {
    summary,
    facing,
    links: all('a').length,
    routes: all('.matrix-list li').length,
    topics: topics.length,
  }
}

async function print() {
  const b = await boot()
  try {
    const faults = []
    const p = await b.newPage({ viewport: { width: 1250, height: 1100 }, serviceWorkers: 'block' })
    await p.route(/^https?:/, (r) => {
      faults.push(r.request().url())
      return r.abort()
    })
    p.on('pageerror', (e) => faults.push(e.message.slice(0, 80)))
    await p.goto(url(file), { waitUntil: 'domcontentloaded' })
    await p.emulateMedia({ media: 'print' })
    await p.addStyleTag({ content: style })
    const { summary, facing, links, routes, topics } = await p.evaluate(prepare)
    fs.writeFileSync(path.join(logs, 'facing.json'), JSON.stringify(facing, null, 2))
    const errors = summary.filter((s) => s.spill > 0 || s.over.length)
    fs.writeFileSync(path.join(logs, 'leaves.json'), JSON.stringify(summary, null, 2))
    if (errors.length) console.log('Overflow', errors.slice(0, 8))
    assert.equal(errors.length, 0)
    assert.deepEqual(faults, [])
    const bytes = await p.pdf({
      path: pdf,
      printBackground: true,
      preferCSSPageSize: true,
      tagged: true,
      outline: true,
    })
    console.log(
      'V10 product manual',
      summary.length,
      'pages,',
      topics,
      'topics,',
      routes,
      'routes,',
      links,
      'links,',
      bytes.length,
      'bytes',
    )
  } finally {
    await b.close()
  }
}
print().catch((e) => {
  console.error(e.message.slice(0, 500))
  process.exitCode = 1
})
