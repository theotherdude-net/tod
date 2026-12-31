import { useEffect, useState } from 'react'

export interface Range { from: string; to: string }

/** Whole days in the browser's zone, as the times on these pages are. */
export const rangeParams = ({ from, to }: Range) => ({
  ...(from && { date_from: new Date(from + 'T00:00:00').toISOString() }),
  ...(to && { date_to: new Date(to + 'T23:59:59.999').toISOString() }),
})

/** The value once it has stopped changing, so typing is one search. */
export function useSettled<T>(value: T, ms = 300) {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return settled
}
