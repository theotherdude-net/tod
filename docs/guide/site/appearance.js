// Read the existing website preference before the first paint. Only the switch saves a choice.
(() => {
  const key = 'tod-site-appearance'
  const root = document.documentElement
  const bar = document.querySelector('meta[name="theme-color"]')
  const savedDark = () => {
    try { return localStorage.getItem(key) === 'dark' }
    catch { return false }
  }
  const paint = dark => {
    root.classList.toggle('dark', dark)
    bar.content = dark ? '#0f0f12' : '#f5f5f7'
  }
  paint(savedDark())

  document.addEventListener('DOMContentLoaded', () => {
    const buttons = document.querySelectorAll('#theme, #theme-menu')
    const screens = Array.from(document.querySelectorAll('img[data-dark]'), image => ({
      image, light: image.getAttribute('src'), dark: image.dataset.dark
    }))
    function show(dark) {
      paint(dark)
      const next = dark ? 'Use light theme' : 'Use dark theme'
      for (const button of buttons) {
        button.hidden = false
        button.title = next
        button.setAttribute('aria-label', next)
        if (!button.querySelector('svg')) button.textContent = next
      }
      for (const screen of screens) {
        const src = dark ? screen.dark : screen.light
        if (screen.image.getAttribute('src') !== src) screen.image.src = src
      }
    }
    show(root.classList.contains('dark'))
    for (const button of buttons) {
      button.onclick = () => {
        const dark = !root.classList.contains('dark')
        show(dark)
        try { localStorage.setItem(key, dark ? 'dark' : 'light') }
        catch { /* The current page still works without storage. */ }
      }
    }
    addEventListener('pageshow', event => {
      if (event.persisted) show(savedDark())
    })
  })
})()
