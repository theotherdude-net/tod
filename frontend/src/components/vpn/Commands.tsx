import { useState } from 'react'
import { Button } from '@/components/ui/button'

/** Commands to run on a router, with a way to copy them. */
export function Commands({ lines }: { lines: string[] }) {
  const [said, setSaid] = useState('')
  const text = lines.join('\n')
  return (
    <div>
      <pre className="select-all whitespace-pre-wrap rounded-lg bg-elevated p-4 font-mono text-xs [overflow-wrap:anywhere]">{text}</pre>
      <div className="mt-3 flex items-center gap-3">
        <Button type="button" size="sm" variant="secondary" onClick={async () => {
          try {
            await navigator.clipboard.writeText(text)
            setSaid('Copied')
          } catch {
            // Browsers allow this only over HTTPS or on localhost.
            setSaid('This browser did not allow copying. Select the commands and copy them.')
          }
        }}>Copy commands</Button>
        <span role="status" className="text-text-secondary">{said}</span>
      </div>
    </div>
  )
}
