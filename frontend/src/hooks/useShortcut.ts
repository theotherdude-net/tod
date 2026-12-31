import { useEffect, useRef } from 'react'

function blocked(e: KeyboardEvent) {
  if (e.defaultPrevented || e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return true
  if (document.querySelector('[aria-modal="true"], [role="dialog"][data-state="open"]')) return true
  const el = e.target
  return (
    el instanceof HTMLElement &&
    (el.isContentEditable ||
      !!el.closest('input,textarea,select,[role="combobox"],[role="listbox"],[role="menu"]') ||
      (e.key === 'Enter' && !!el.closest('button,a,[role="button"]')))
  )
}

/**
 * Hook to register a single-key keyboard shortcut.
 * Skips when focus is in INPUT, TEXTAREA, or contentEditable elements.
 */
export function useShortcut(key: string, callback: () => void, enabled = true) {
  const callbackRef = useRef(callback)
  useEffect(() => {
    callbackRef.current = callback
  })

  useEffect(() => {
    if (!enabled) return

    const handler = (e: KeyboardEvent) => {
      if (blocked(e)) return
      if (e.key === key) {
        e.preventDefault()
        callbackRef.current()
      }
    }

    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [key, enabled])
}

/**
 * Hook to register a two-key sequence shortcut (e.g., "g" then "d").
 * The second key must be pressed within 1 second of the first.
 * Skips when focus is in INPUT, TEXTAREA, or contentEditable elements.
 */
export function useSequenceShortcut(keys: [string, string], callback: () => void, enabled = true) {
  const callbackRef = useRef(callback)
  useEffect(() => {
    callbackRef.current = callback
  })
  const [first, second] = keys

  useEffect(() => {
    if (!enabled) return

    // A control can stop the next key before it bubbles to the window.
    // Consume it in capture, but only act if that same event reaches the handler.
    const matches = new WeakSet<KeyboardEvent>()
    let timer: number | undefined

    function cancel() {
      window.removeEventListener('keydown', observeNext, true)
      window.clearTimeout(timer)
      timer = undefined
    }

    function observeNext(e: KeyboardEvent) {
      cancel()
      if (e.key === second) matches.add(e)
    }

    function handler(e: KeyboardEvent) {
      const matched = matches.delete(e)
      if (blocked(e)) return
      if (matched) {
        e.preventDefault()
        callbackRef.current()
      } else if (e.key === first) {
        window.addEventListener('keydown', observeNext, true)
        timer = window.setTimeout(cancel, 1000)
      }
    }

    window.addEventListener('keydown', handler)
    return () => {
      cancel()
      window.removeEventListener('keydown', handler)
    }
  }, [first, second, enabled])
}
