export function Skeleton() {
  return <span className="inline-block h-4 w-24 max-w-full rounded bg-elevated motion-safe:animate-pulse" aria-hidden />
}

export function LoadingText({ text = 'Loading…' }: { text?: string }) {
  return <span role="status" className="inline-flex items-center gap-2 text-xs text-text-muted"><Skeleton />{text}</span>
}
