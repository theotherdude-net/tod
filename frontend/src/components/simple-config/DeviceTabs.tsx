import { NativeSelect } from '@/components/ui/native-select'
import type { Section } from './deviceSections'

/** The parts of a device page: tabs, or a list to choose from on a phone. */
export function DeviceTabs({ sections, active, onChange }: { sections: Section[]; active: string; onChange: (id: string) => void }) {
  return (
    <>
      <NativeSelect aria-label="Device section" className="mb-4 w-full p-2 md:hidden" value={active} onChange={(e) => onChange(e.target.value)}>
        {sections.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
      </NativeSelect>
      <nav aria-label="Device section" className="place-tabs max-md:!hidden">
        {sections.map((s) => (
          <button type="button" key={s.id} aria-current={active === s.id ? 'page' : undefined} onClick={() => onChange(s.id)} data-testid={`tab-${s.id}`}>
            {s.label}
          </button>
        ))}
      </nav>
    </>
  )
}
