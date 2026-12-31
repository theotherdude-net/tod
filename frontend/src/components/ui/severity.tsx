const colors: Record<string, string> = {
  critical: 'fill-[hsl(var(--tod-dot-error))]',
  warning: 'fill-[hsl(var(--tod-dot-warning))]',
}

/** How serious an alert is: the word, with a mark beside it. One width, so what follows lines up. */
export function Severity({ value }: { value: string }) {
  return (
    <span className="inline-flex w-20 shrink-0 items-center gap-2 text-sm capitalize">
      <svg aria-hidden viewBox="0 0 10 10" className={'size-2.5 shrink-0 ' + (colors[value] ?? 'fill-unknown')}>
        <circle cx="5" cy="5" r="5" />
      </svg>
      {value}
    </span>
  )
}
