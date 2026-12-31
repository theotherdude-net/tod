'use strict'
const fs = require('node:fs'),
  assert = require('node:assert/strict')
const from = (file) => fs.readFileSync(file, 'utf8')
const esc = (s) =>
  String(s).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
const rich = (s) =>
  esc(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
const slug = (s) => {
  assert(/^[a-z0-9-]+$/.test(s))
  return s
}
const clock = (s) => {
  assert(Number.isFinite(s) && s >= 0, 'Scene missing from final timeline')
  return Math.floor(s / 60) + ':' + String(Math.floor(s) % 60).padStart(2, '0')
}
function glyph(name) {
  const path = {
    note: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.3"/>',
    check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 2.7 3 5.5-6"/>',
    warning:
      '<path d="M11 4a1.2 1.2 0 0 1 2 0l8.1 14a1.2 1.2 0 0 1-1 1.8H3.9a1.2 1.2 0 0 1-1-1.8L11 4Z"/><path d="M12 9v4m0 3v.1"/>',
    link: '<path d="M6 18 18 6M7 6h11v11"/>',
  }
  return (
    '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round">' +
    path[name] +
    '</svg>'
  )
}
const schemas = (id, title, blocks) => ({ id, title, blocks })
function paginate(step) {
  const { id, title, blocks: b } = step
  // Keep each command on the same page as its instructions. Never split a figure from its caption.
  const first = (blocks) => schemas(id, title, blocks)
  const more = (t, blocks) => schemas(id + '-continued', t, blocks)
  const splitAt = (type) => {
    const n = b.findIndex((t) => t.type === type)
    assert(n > 0, 'Revisit ' + id + ' split')
    return n
  }
  if (id === 'host-check') {
    const n = splitAt('warning')
    return [first(b.slice(0, n)), more('Network and server checks', b.slice(n))]
  }
  if (id === 'caddy-site') {
    const n = b.findIndex((x) => x.type === 'code' && x.text.includes('nano /etc/caddy/Caddyfile')) + 1
    assert(n > 1, 'Keep the Caddy editor command with its explanation')
    assert.equal(b[n].type, 'p')
    return [first(b.slice(0, n)), more('Validate and reload Caddy', b.slice(n))]
  }
  if (id === 'router-access') {
    const [steps, login, services, ssl, user, policy, ...notes] = b
    assert.deepEqual(
      [login.key, services.key, ssl.key, user.key, policy.key],
      ['win-login', 'win-services', 'routercheck', 'win-user', 'win-policy'],
    )
    assert.equal(steps.items.length, 3)
    return [
      first([
        { type: 'steps', items: steps.items.slice(0, 2) },
        { type: 'pair', images: [login, services] },
        ssl,
      ]),
      more('Check the monitoring account', [
        { type: 'steps', start: 3, items: steps.items.slice(2) },
        user,
        policy,
        ...notes,
      ]),
    ]
  }
  if (id === 'emergency-kit') {
    const [steps, window, file, help] = b
    assert.deepEqual([window.key, file.key, help.type], ['kit', 'kit-file', 'details'])
    assert.equal(steps.items.length, 3)
    return [
      first([{ type: 'steps', items: steps.items.slice(0, 1) }, window, help]),
      more('Check the saved PDF', [{ type: 'steps', start: 2, items: steps.items.slice(1) }, file]),
    ]
  }
  if (id === 'address-check') {
    const n = b.findIndex((item) => item.key === 'win-iprow') + 1
    assert.deepEqual(b.filter((item) => item.key).map((item) => item.key), [
      'address',
      'win-iprow',
      'win-wg',
      'win-peers',
    ])
    return [first(b.slice(0, n)), more('Check the interface and peer', b.slice(n))]
  }
  if (id === 'review-block') {
    const n = splitAt('commands')
    return [first(b.slice(0, n)), more('Compare the example commands', b.slice(n))]
  }
  if (id === 'monitoring' && b.some((item) => item.key === 'readings-new')) {
    const n = splitAt('details')
    return [first(b.slice(0, n)), more('Troubleshooting', b.slice(n))]
  }
  return [first(b)]
}
function build() {
  const guide = JSON.parse(from('install.json')),
    tl = JSON.parse(from('media/full.json'))
  const steps = guide.chapters.flatMap((c) => c.steps),
    spec = { steps: [], chapters: [], figures: [], links: [], sheets: [] }
  assert.equal(guide.chapters.length, 9)
  assert.equal(steps.length, 34)
  const checkout = '../..'
  const artwork = from(checkout + '/frontend/src/components/brand/RugLogo.tsx').match(/<path [^>]+\/>/g)
  assert.equal(artwork.length, 2)
  const brand =
    '<div class="wordmark"><svg aria-hidden="true" viewBox="0 0 40 40">' +
    artwork.join('').replaceAll('strokeWidth', 'stroke-width') +
    '</svg>The Other Dude<span>V10</span></div>'
  const faces = guide.chapters
    .map((c) => {
      const record = { id: c.id, title: c.title, time: clock(tl.times[c.scene]), start: c.steps[0].id }
      spec.chapters.push(record)
      return c.steps.flatMap((step, i) => {
        const part = paginate(step),
          n = steps.indexOf(step) + 1
        const meta = {
          n,
          id: step.id,
          title: step.title,
          time: clock(tl.times[step.scene]),
          context: step.context,
          chapter: c.title,
        }
        spec.steps.push(meta)
        return part.map((s, j) => ({
          ...s,
          meta,
          start: i === 0 && j === 0,
          part: j + 1,
          parts: part.length,
        }))
      })
    })
    .flat()
  const pg = Object.fromEntries(faces.map((face, i) => [face.id, i + 2]))
  assert.equal(Object.keys(pg).length, faces.length)
  const target = (key, title, cls = '') =>
    '<a class="' + cls + '" href="#sheet-' + slug(key) + '">' + title + '</a>'
  const header = (label, start = false) =>
    '<header class="folio-head">' +
    brand +
    (start ? '<h1>' : '<span class="chapter">') +
    esc(label) +
    (start ? '</h1>' : '</span>') +
    '</header>'
  function footer(n, next) {
    const left =
      n === 1
        ? '<span>Video · ' + clock(Math.ceil(tl.duration)) + '</span>'
        : target('index', 'Contents', 'return')
    const forward = next
      ? target(
          next.id,
          (n === 1 ? 'Begin · ' : next.part > 1 ? 'Continue · ' : 'Next · ') + esc(next.title),
          'turn',
        )
      : ''
    return (
      '<footer class="folio-foot">' + left + forward + '<span class="page-number">' + n + '</span></footer>'
    )
  }
  const contents = guide.chapters.map((c, i) => {
    const items = c.steps
      .map((s) =>
        target(
          s.id,
          '<i>' +
            String(steps.indexOf(s) + 1) +
            '</i><span>' +
            esc(s.title) +
            '</span><b>' +
            pg[s.id] +
            '</b>',
          'item',
        ),
      )
      .join('')
    return (
      '<section class="table-group"><div class="index-chapter">' +
      target(c.steps[0].id, esc(c.title)) +
      '<time>' +
      spec.chapters[i].time +
      '</time></div>' +
      items +
      '</section>'
    )
  })
  const intro =
    '<div class="index-intro"><h1>Installation guide</h1><p>Set up a Linux server, connect a MikroTik router and check its first readings.</p></div>'
  const helper = pg['monitoring-continued']
  const hint =
    '<p class="intro-note">Times match the video. Select a task to open its page.</p>' +
    (helper ? target('monitoring-continued', 'Troubleshooting · ' + helper, 'help-jump') : '')
  const index =
    '<section id="sheet-index" class="leaf index">' +
    header('Contents') +
    '<div class="copy-area">' +
    intro +
    '<div class="column-list"><div>' +
    contents.slice(0, 5).join('') +
    '</div><div>' +
    contents.slice(5).join('') +
    hint +
    '</div></div></div>' +
    footer(1, faces[0]) +
    '</section>'
  const body = faces
    .map((s, i) => {
      const n = i + 2,
        meta = s.meta,
        layout = {
          page: n,
          id: s.id,
          title: s.title,
          step: meta.n,
          figures: [],
          part: s.part,
          parts: s.parts,
        }
      spec.sheets.push(layout)
      function blocks(list) {
        const manualTopic = (url) => /^#manual\/[a-z][a-z0-9-]*$/.test(url)
        let inLinks = false
        return list
          .map((b, i) => {
            const t = b.type,
              v = b.text ?? ''
            // A companion manual topic is a reading reference on paper.
            if (t === 'link' && manualTopic(b.url)) {
              const page = Number.isInteger(b.printPage) ? ', page ' + b.printPage : ''
              return '<p>' + rich(v) + page + '</p>'
            }
            if (t === 'link') {
              assert(/^https:\/\/[A-Za-z0-9.-]+\//.test(b.url), 'Non-HTTPS link')
              spec.links.push({ url: b.url, page: n })
              const start = inLinks ? '' : '<div class="links">'
              inLinks = list[i + 1]?.type === 'link' && !manualTopic(list[i + 1].url)
              return (
                start +
                '<a href="' +
                esc(b.url) +
                '">' +
                rich(v) +
                glyph('link') +
                '</a>' +
                (inLinks ? '' : '</div>')
              )
            }
            if (t === 'p') return '<p>' + rich(v) + '</p>'
            if (t === 'bullets' || t === 'steps') {
              const tag = t === 'steps' ? 'ol' : 'ul'
              return (
                '<' +
                tag +
                (b.start ? ' start="' + b.start + '"' : '') +
                '>' +
                b.items.map((k) => '<li>' + rich(k) + '</li>').join('') +
                '</' +
                tag +
                '>'
              )
            }
            if (t === 'image') {
              const name = slug(b.key),
                file = 'images/' + name + '.png'
              const bytes = fs.readFileSync(file)
              assert.equal(bytes.subarray(0, 8).toString('hex'), '89504e470d0a1a0a')
              const w = bytes.readUInt32BE(16),
                h = bytes.readUInt32BE(20),
                ratio = w / h
              const weight = ratio < 1.25 ? 1.24 : ratio < 2 ? 0.92 : ratio < 3 ? 0.78 : 0.68
              assert(b.caption && b.alt)
              spec.figures.push({ key: name, page: n, w, h, caption: b.caption })
              layout.figures.push(name)
              return (
                '<figure class="shot" data-figure="' +
                name +
                '" style="--weight:' +
                weight +
                '"><img alt="' +
                esc(b.alt) +
                '" src="../../' +
                file +
                '"><figcaption>' +
                rich(b.caption) +
                '</figcaption></figure>'
              )
            }
            if (t === 'pair') return '<div class="duo">' + blocks(b.images) + '</div>'
            if (t === 'details')
              return (
                '<section class="supplement" aria-label="' +
                esc(b.title) +
                '"><p class="detail-name">' +
                rich(b.title) +
                '</p>' +
                blocks(b.blocks) +
                '</section>'
              )
            if (['warning', 'note', 'check'].includes(t)) {
              return (
                '<aside class="' +
                t +
                '">' +
                glyph(t) +
                '<div>' +
                (b.title ? '<b>' + rich(b.title) + '</b>' : '') +
                rich(v) +
                '</div></aside>'
              )
            }
            if (t === 'code') {
              assert(!/(?:private|preshared)-key=/.test(v))
              const maxLen = Math.max(...v.split('\n').map((k) => k.length))
              return (
                '<div class="code' +
                (maxLen >= 87 ? ' long' : '') +
                '" style="--maxcode:' +
                Math.min(10.55, 798 / maxLen).toFixed(2) +
                'pt"><div class="code-name">' +
                rich(b.label) +
                '</div><pre><code>' +
                esc(v) +
                '</code></pre></div>'
              )
            }
            if (t === 'commands') {
              assert.equal(b.lines.length, 3)
              assert(b.lines.some((x) => x.includes('private-key="DEMO')))
              assert(b.lines.some((x) => x.includes('preshared-key="DEMO')))
              return (
                '<div class="demonstration"><div class="code-name">Example only · Use your own commands</div><ol>' +
                b.lines
                  .map(
                    (line) =>
                      '<li><code>' +
                      line
                        .split(' ')
                        .map((word) => '<span class="argument">' + esc(word) + '</span>')
                        .join(' ') +
                      '</code></li>',
                  )
                  .join('') +
                '</ol></div>'
              )
            }
            throw Error('Unhandled block ' + t)
          })
          .join('')
      }
      function helpList() {
        const find = faces.flatMap((a) =>
          a.blocks.filter((b) => b.type === 'details' && a.id !== s.id).map((b) => [a.id, b.title]),
        )
        const row = ([id, t]) => target(id, '<span>' + rich(t) + '</span><b>' + pg[id] + '</b>', 'help-row')
        const cut = Math.ceil(find.length / 2)
        return (
          '<section class="jump-list"><p class="detail-name">Help by task</p><div class="pairs"><div>' +
          find.slice(0, cut).map(row).join('') +
          '</div><div>' +
          find.slice(cut).map(row).join('') +
          '</div></div></section>'
        )
      }
      const stepHead =
        '<div class="stephead"><span class="n">Step ' +
        meta.n +
        (s.parts > 1 ? ' · ' + s.part + ' of ' + s.parts : '') +
        '</span><span class="where">' +
        esc(meta.context) +
        '</span><span class="watch">Video <time>' +
        meta.time +
        '</time></span></div>'
      return (
        '<section id="sheet-' +
        slug(s.id) +
        '" class="leaf install">' +
        header(meta.chapter, s.start) +
        '<div class="copy-area">' +
        stepHead +
        '<h2>' +
        esc(s.title) +
        '</h2><article class="body">' +
        blocks(s.blocks) +
        (s.id === 'monitoring-continued' ? helpList() : '') +
        '</article></div>' +
        footer(n, faces[i + 1]) +
        '</section>'
      )
    })
    .join('\n')
  assert.equal(spec.figures.length, 53)
  assert.deepEqual(
    spec.figures.slice(-2).map((f) => f.key),
    ['readings', 'readings-new'],
  )
  assert.equal(new Set(spec.figures.map((f) => f.key)).size, spec.figures.length)
  const html =
    '<!doctype html><html lang="en" class="print-edition"><head><meta charset="utf-8"><title>The Other Dude V10 · Installation guide</title><link rel="stylesheet" href="../../site/print.css"><link rel="stylesheet" href="../install.css"></head><body id="folio">' +
    index +
    body +
    '</body></html>'
  return { spec, html }
}
module.exports = { build }
