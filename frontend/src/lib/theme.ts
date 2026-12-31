const THEME_STORAGE_KEY = 'tod-ui-state'

export type Theme = 'dark' | 'light'

/**
 * Apply theme class to <html> element.
 * Called both during initialization and on toggle.
 */
export function applyTheme(theme: Theme): void {
  const root = document.documentElement
  const bar = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
  if (bar) bar.content = theme === 'dark' ? '#0f0f12' : '#f5f5f7'
  if (theme === 'dark') {
    root.classList.add('dark')
  } else {
    root.classList.remove('dark')
  }
}

// Read the same preference before first paint and when constructing the UI store.
export function getInitialTheme(): Theme {
  try {
    const saved = JSON.parse(localStorage.getItem(THEME_STORAGE_KEY) ?? 'null')?.state?.theme
    if (saved === 'light' || saved === 'dark') return saved
  } catch {
    // Blocked or unreadable storage starts with the same default as a new browser.
  }
  return 'light'
}

export function initializeTheme(): void {
  applyTheme(getInitialTheme())
}
