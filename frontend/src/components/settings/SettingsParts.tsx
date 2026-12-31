import type { ReactNode } from 'react'
import { Link } from '@tanstack/react-router'
import { ChevronRight } from 'lucide-react'

export function SettingsGroup({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-8 text-sm" aria-label={title}>
      <h2 className="mb-2 text-base font-semibold">{title}</h2>
      <div className="divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel">{children}</div>
    </section>
  )
}

/** One thing to know or do: what it is on the left, the way to act on the right. */
export function SettingsRow({ title, about, children }: { title: ReactNode; about?: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-6 py-3.5">
      <div className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
        <p className="font-medium">{title}</p>
        {about && <div className="mt-0.5 text-text-secondary">{about}</div>}
      </div>
      {children}
    </div>
  )
}

export function SettingsLink({ to, title, about }: { to: string; title: string; about: string }) {
  return (
    <Link to={to} className="flex items-center gap-4 px-6 py-3.5 hover:bg-elevated/60">
      <span className="min-w-0 flex-1">
        <span className="block font-medium">{title}</span>
        <span className="mt-0.5 block text-text-secondary">{about}</span>
      </span>
      <ChevronRight aria-hidden className="size-4 shrink-0 text-text-muted" />
    </Link>
  )
}
