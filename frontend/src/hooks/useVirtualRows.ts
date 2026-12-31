import { useVirtualizer } from '@tanstack/react-virtual'

// Keep the mutable virtualizer here. Callers render a snapshot, even when memoized.
export function useVirtualRows(options: Parameters<typeof useVirtualizer<HTMLDivElement, HTMLElement>>[0]) {
  'use no memo'
  // eslint-disable-next-line react-hooks/incompatible-library -- read live scroll state on every render
  const list = useVirtualizer(options)
  return {
    rows: list.getVirtualItems(),
    height: list.getTotalSize(),
    measureElement: list.measureElement,
  }
}
