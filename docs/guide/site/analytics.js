// Only the official Pages build includes this script. Copies on other hosts stay quiet.
(() => {
  'use strict'
  if (location.origin !== 'https://theotherdude.net') return
  const agents = ['/agents/', '/agents/index.html'].includes(location.pathname)
  if (!agents && !['/', '/index.html'].includes(location.pathname)) return
  if (navigator.globalPrivacyControl || navigator.doNotTrack === '1' || window.doNotTrack === '1') return

  const notice = document.createElement('small')
  notice.className = 'site-only'
  notice.style.flexBasis = '100%'
  notice.textContent = 'We use self-hosted, cookie-free analytics to measure page views, reading time and scroll depth.'
  document.querySelector(agents ? 'main' : '#welcome footer').append(notice)

  // Only use the reader's resolved destinations. Never forward typed text or raw URLs.
  function destination() {
    if (agents) return '/agents/'
    if (document.documentElement.dataset.page === 'guide') return '/#install'
    const topic = document.querySelector('#reference article.current')
    if (topic) return '/docs/' + topic.dataset.ref + '.html'
    return document.querySelector('.places [data-place="manual"][aria-current="page"]') ? '/docs.html' : '/'
  }

  function send(endpoint, body) {
    fetch('https://telemetry.theotherdude.net/px' + endpoint, {
      method: body ? 'POST' : 'GET', body, mode: 'no-cors', keepalive: true,
      credentials: 'omit', referrerPolicy: 'no-referrer', cache: 'no-store',
    }).catch(() => {}) // No retries or interruptions if the collector is unavailable.
  }

  let path = '', started = null, elapsed = 0, depth = 0
  const instructions = document.getElementById('instructions')
  function measure() {
    if (started === null) return
    const area = path === '/#install' && instructions.clientHeight < instructions.scrollHeight
      ? instructions : document.scrollingElement
    const percent = Math.round(100 * (area.scrollTop + area.clientHeight) / area.scrollHeight)
    depth = Math.max(depth, Math.min(100, percent))
  }

  function pause() {
    if (started === null) return
    elapsed += performance.now() - started
    started = null
    send('/beacon', new URLSearchParams({ p: path, top: Math.round(elapsed), sd: depth }))
  }

  function show() {
    if (document.hidden) return
    const next = destination()
    if (next !== path) {
      pause()
      path = next
      elapsed = depth = 0
      // The video advances the installation steps automatically. Count the guide once.
      const title = path === '/#install' ? 'Installation guide · The Other Dude V10' : document.title
      send('?' + new URLSearchParams({ p: path, t: title }))
    }
    if (started === null) started = performance.now()
    measure()
  }

  // The reader updates its title after choosing a page, including Back and Forward.
  if (!agents) new MutationObserver(show).observe(document.querySelector('title'), { childList: true })
  window.addEventListener('scroll', measure, { passive: true })
  instructions?.addEventListener('scroll', measure, { passive: true })
  document.addEventListener('visibilitychange', () => document.hidden ? pause() : show())
  window.addEventListener('pagehide', pause)
  window.addEventListener('pageshow', show)
  show()
})()
