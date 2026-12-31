import { afterEach, expect, it, vi } from 'vitest'
import { getInitialTheme, initializeTheme } from './theme'

afterEach(() => {
  document.documentElement.classList.remove('dark')
  vi.unstubAllGlobals()
})

it('uses the saved appearance before the first render', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
  vi.stubGlobal('localStorage', { getItem: () => JSON.stringify({ state: { theme: 'dark' } }) })
  initializeTheme()
  expect(document.documentElement.classList.contains('dark')).toBe(true)
  expect(getInitialTheme()).toBe('dark')
})

it('uses light when the saved setting is missing or corrupt on a light system', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
  vi.stubGlobal('localStorage', { getItem: () => null })
  expect(getInitialTheme()).toBe('light')
  vi.stubGlobal('localStorage', { getItem: () => '{' })
  expect(getInitialTheme()).toBe('light')
})

it('starts in Beacon even on a dark system unless Sonar was selected', () => {
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: q === '(prefers-color-scheme: dark)' }))
  for (const value of [null, '{', '{"state":{"theme":"other"}}', '{"state":{"theme":"light"}}']) {
    vi.stubGlobal('localStorage', { getItem: () => value })
    document.documentElement.classList.add('dark')
    initializeTheme()
    expect(document.documentElement.classList.contains('dark')).toBe(false)
    expect(getInitialTheme()).toBe('light')
  }
})

it('can start in light mode with browser storage disabled', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  vi.stubGlobal('localStorage', { getItem: () => { throw new DOMException('Blocked', 'SecurityError') } })
  expect(getInitialTheme()).toBe('light')
})
