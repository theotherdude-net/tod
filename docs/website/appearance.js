// Runs before the stylesheets, so a saved choice applies on the first paint.
// Without JavaScript, palette-system.css follows the system setting.
(() => {
  const key = 'tod-site-appearance'
  const root = document.documentElement
  const media = matchMedia('(prefers-color-scheme: dark)')
  let choice
  try { choice = localStorage.getItem(key) } catch { /* Storage may be blocked. */ }
  if (choice !== 'dark' && choice !== 'light') choice = null

  function paint() {
    const mode = choice || (media.matches ? 'dark' : 'light')
    root.dataset.theme = mode
    for (const button of document.querySelectorAll('.appearance button')) {
      button.setAttribute('aria-pressed', String(button.dataset.mode === mode))
    }
  }

  paint()
  media.addEventListener('change', paint)
  document.addEventListener('DOMContentLoaded', () => {
    const group = document.createElement('div')
    group.className = 'appearance'
    group.setAttribute('role', 'group')
    group.setAttribute('aria-label', 'Appearance')
    const icons = {
      light: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42"/>',
      dark: '<path d="M20.985 12.486A9 9 0 1 1 11.514 3a7 7 0 0 0 9.471 9.486Z"/>',
    }
    for (const mode of Object.keys(icons)) {
      const button = document.createElement('button')
      button.type = 'button'
      button.dataset.mode = mode
      button.title = mode === 'light' ? 'Light theme' : 'Dark theme'
      button.setAttribute('aria-label', button.title)
      button.innerHTML = '<svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">' + icons[mode] + '</svg>'
      button.addEventListener('click', () => {
        choice = mode
        paint()
        try { localStorage.setItem(key, mode) } catch { /* Keep the choice on this page. */ }
      })
      group.append(button)
    }
    document.querySelector('.topbar').append(group)
    paint()

    // On a phone the menu covers the page, so close it after a jump within the page.
    const nav = document.getElementById('nav')
    nav.addEventListener('click', event => {
      if (event.target.closest('a') && nav.matches(':popover-open')) nav.hidePopover()
    })
    // Show the current entry when the sidebar is longer than the window.
    const current = nav.querySelector('[aria-current]')
    if (current) nav.scrollTop = current.offsetTop - nav.clientHeight / 2
  })
})()
