import { fireEvent, renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useSequenceShortcut, useShortcut } from '../useShortcut'

afterEach(() => document.body.replaceChildren())

it('keeps keyboard navigation out of controls, modal dialogs and modified keys', () => {
  const move = vi.fn()
  const open = vi.fn()
  const go = vi.fn()
  renderHook(() => {
    useShortcut('k', move)
    useShortcut('Enter', open)
    useSequenceShortcut(['g', 'v'], go)
  })
  const select = document.body.appendChild(document.createElement('select'))
  const link = document.body.appendChild(document.createElement('a'))
  fireEvent.keyDown(document.body, { key: 'g' })
  fireEvent.keyDown(select, { key: 'v' })
  fireEvent.keyDown(document.body, { key: 'v' })
  fireEvent.keyDown(link, { key: 'Enter' })
  fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true })
  select.setAttribute('aria-modal', 'true')
  fireEvent.keyDown(document.body, { key: 'k' })
  expect(move).not.toHaveBeenCalled()
  expect(open).not.toHaveBeenCalled()
  expect(go).not.toHaveBeenCalled()
  select.remove()
  for (const key of ['g', 'v', 'k', 'Enter']) fireEvent.keyDown(document.body, { key })
  for (const action of [move, open, go]) expect(action).toHaveBeenCalledTimes(1)
})

it('cancels navigation when a focused button handles Space before it reaches the window', () => {
  const overview = vi.fn()
  const devices = vi.fn()
  const button = document.body.appendChild(document.createElement('button'))
  button.focus()
  button.addEventListener('keydown', event => {
    if (event.key === ' ') event.stopPropagation()
  })
  renderHook(() => {
    useSequenceShortcut(['g', 'd'], overview)
    useSequenceShortcut(['g', 'v'], devices)
  })

  for (const key of ['d', 'v']) {
    fireEvent.keyDown(button, { key: 'g' })
    expect(fireEvent.keyDown(button, { key: ' ' })).toBe(true)
    expect(fireEvent.keyDown(button, { key })).toBe(true)
  }
  expect(overview).not.toHaveBeenCalled()
  expect(devices).not.toHaveBeenCalled()

  for (const key of ['d', 'v']) {
    fireEvent.keyDown(button, { key: 'g' })
    expect(fireEvent.keyDown(button, { key })).toBe(false)
  }
  expect(overview).toHaveBeenCalledTimes(1)
  expect(devices).toHaveBeenCalledTimes(1)
})

it('respects a component that consumes the second key without leaving a shortcut armed', () => {
  const go = vi.fn()
  renderHook(() => useSequenceShortcut(['g', 'v'], go))
  const target = document.body.appendChild(document.createElement('button'))
  for (const block of ['stopPropagation', 'preventDefault'] as const) {
    fireEvent.keyDown(target, { key: 'g' })
    target.addEventListener('keydown', event => event[block](), { once: true })
    fireEvent.keyDown(target, { key: 'v' })
    fireEvent.keyDown(target, { key: 'v' })
  }
  expect(go).not.toHaveBeenCalled()
})

it('resets on modifiers, composition, text entry and a dialog opening mid-sequence', () => {
  const go = vi.fn()
  renderHook(() => useSequenceShortcut(['g', 'v'], go))
  const input = document.body.appendChild(document.createElement('input'))
  for (const modifier of ['metaKey', 'ctrlKey', 'altKey', 'isComposing']) {
    fireEvent.keyDown(document.body, { key: 'g' })
    fireEvent.keyDown(document.body, { key: 'v', [modifier]: true })
  }
  fireEvent.keyDown(document.body, { key: 'g' })
  fireEvent.keyDown(input, { key: 'v' })
  fireEvent.keyDown(document.body, { key: 'g' })
  const dialog = document.body.appendChild(document.createElement('div'))
  dialog.setAttribute('role', 'dialog')
  dialog.dataset.state = 'open'
  fireEvent.keyDown(document.body, { key: 'v' })
  dialog.remove()
  fireEvent.keyDown(document.body, { key: 'v' })
  expect(go).not.toHaveBeenCalled()
})

it('restarts the one-second window on a repeated first key and clears it on interruption and timeout', () => {
  vi.useFakeTimers()
  try {
    const go = vi.fn()
    renderHook(() => useSequenceShortcut(['g', 'v'], go))
    const press = (key: string) => fireEvent.keyDown(document.body, { key })
    press('g')
    vi.advanceTimersByTime(900)
    press('g')
    vi.advanceTimersByTime(900)
    press('v')
    expect(go).toHaveBeenCalledTimes(1)
    expect(vi.getTimerCount()).toBe(0)
    press('g')
    press('x')
    expect(vi.getTimerCount()).toBe(0)
    press('g')
    vi.advanceTimersByTime(1000)
    press('v')
    expect(go).toHaveBeenCalledTimes(1)
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    vi.useRealTimers()
  }
})

it('drops a pending first key when disabled, enabled again or unmounted', () => {
  vi.useFakeTimers()
  try {
    const go = vi.fn()
    const hook = renderHook((enabled: boolean) => useSequenceShortcut(['g', 'v'], go, enabled), { initialProps: true })
    fireEvent.keyDown(document.body, { key: 'g' })
    hook.rerender(false)
    expect(vi.getTimerCount()).toBe(0)
    hook.rerender(true)
    fireEvent.keyDown(document.body, { key: 'v' })
    expect(go).not.toHaveBeenCalled()
    fireEvent.keyDown(document.body, { key: 'g' })
    hook.unmount()
    expect(vi.getTimerCount()).toBe(0)
    fireEvent.keyDown(document.body, { key: 'v' })
    expect(go).not.toHaveBeenCalled()
  } finally {
    vi.useRealTimers()
  }
})
