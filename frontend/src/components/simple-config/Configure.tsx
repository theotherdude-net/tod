import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { Input } from '@/components/ui/input'
import { ALL_SUBJECTS, JOBS, SUBJECTS, type Subject } from './deviceSections'

const list = 'divide-y divide-border-subtle overflow-hidden rounded-lg border border-border bg-panel text-sm'

function Choice({ subject, open }: { subject: Subject; open: (id: string) => void }) {
  return (
    <li>
      <button type="button" onClick={() => open(subject.id)} className="flex w-full items-center gap-4 px-6 py-3 text-left hover:bg-elevated/60">
        <span className="min-w-0 flex-1">
          <span className="block font-medium">{subject.label}</span>
          <span className="block text-text-secondary">{subject.says}</span>
        </span>
        <ChevronRight aria-hidden className="size-4 shrink-0 text-text-muted" />
      </button>
    </li>
  )
}

/** The front page of a router's configuration: a box to find a setting, common jobs, then everything by subject. */
function Front({ open }: { open: (id: string) => void }) {
  const [term, setTerm] = useState('')
  const wanted = term.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const found = ALL_SUBJECTS.filter((s) => {
    const text = `${s.label} ${s.says} ${s.also ?? ''}`.toLowerCase()
    return wanted.every((word) => text.includes(word))
  })
  return (
    <>
      <Input type="search" aria-label="Find a setting" placeholder="Find a setting, such as VLAN or port forwarding" className="h-10 max-w-md"
        value={term} onChange={(e) => setTerm(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && wanted.length && found[0]) open(found[0].id) }} />
      {wanted.length > 0 ? (
        found.length ? <ul aria-label="Settings found" className={'mt-5 ' + list}>{found.map((s) => <Choice key={s.id} subject={s} open={open} />)}</ul>
          : <p role="status" className="mt-5 text-sm text-text-secondary">No setting matches. WinBox, at the top of the page, has every RouterOS menu.</p>
      ) : (
        <>
          <section aria-labelledby="configure-jobs" className="!mt-7">
            <h2 id="configure-jobs" className="mb-2 text-base font-semibold">Common jobs</h2>
            <ul className="grid overflow-hidden rounded-lg border border-border bg-panel py-1.5 text-sm md:grid-cols-2">{JOBS.map((s) => <Choice key={s.id} subject={s} open={open} />)}</ul>
          </section>
          <section aria-labelledby="configure-all" className="!mt-9">
            <h2 id="configure-all" className="mb-4 text-base font-semibold">Everything on this router</h2>
            <div className="grid gap-x-8 gap-y-7 text-sm sm:grid-cols-2 lg:grid-cols-4">
              {SUBJECTS.map((group) => (
                <div key={group.label}>
                  <h3 className="mb-1.5 text-text-muted">{group.label}</h3>
                  <ul>
                    {group.items.map((s) => (
                      <li key={s.id}>
                        <button type="button" title={s.says} onClick={() => open(s.id)} className="py-1 text-left hover:text-accent">{s.label}</button>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </section>
        </>
      )}
    </>
  )
}

/** Configure: its front page, or one subject with the way back. */
export function Configure({ section, onSection, children }: {
  section: string | null
  onSection: (id: string | null) => void
  /** The subject's own page. */
  children: ReactNode
}) {
  const subject = ALL_SUBJECTS.find((s) => s.id === section)
  const heading = useRef<HTMLHeadingElement>(null)
  // The page changed under the reader: say so, and start at its top.
  const came = useRef(section)
  useEffect(() => {
    if (came.current === section) return
    came.current = section
    heading.current?.focus()
  }, [section])
  if (!subject) return <Front open={onSection} />
  return (
    <>
      <button type="button" onClick={() => onSection(null)} className="-ml-1 inline-flex items-center gap-0.5 text-sm text-accent hover:underline">
        <ChevronLeft aria-hidden className="size-4" />All settings
      </button>
      <h2 ref={heading} tabIndex={-1} className="mt-1 text-xl font-semibold outline-none">{subject.label}</h2>
      <p className="mb-5 mt-0.5 text-sm text-text-secondary">{subject.says}.</p>
      <div className="configure-page">{children}</div>
    </>
  )
}
