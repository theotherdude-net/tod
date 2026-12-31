import { useEffect, useRef, useState } from 'react'
import { FileJson, FolderOpen } from 'lucide-react'
import { Button, buttonVariants } from '@/components/ui/button'
import { prepareDudeFile } from '@/lib/dudeFile'
import {
  archiveSizeError,
  unsupported,
  type ImportMode,
  type DeviceFile,
  type LayoutFile,
} from '@/lib/dudeFormat'

type Props<M extends ImportMode> = {
  mode: M
  tenant: string
  disabled: boolean
  onReady: (file: M extends 'layout' ? LayoutFile : DeviceFile) => void
  onJSON: (file: File) => void
}

export function DudeFilePicker<M extends ImportMode>({
  mode,
  tenant,
  disabled,
  onReady,
  onJSON,
}: Props<M>) {
  const job = useRef<AbortController | null>(null)
  const [working, setWorking] = useState(false)
  const [notice, setNotice] = useState('')
  useEffect(() => () => job.current?.abort(), [tenant])
  async function open(file: File) {
    const task = new AbortController()
    job.current = task
    setWorking(true)
    try {
      const data = await prepareDudeFile(file, tenant, mode, task.signal)
      if (!task.signal.aborted) onReady(data)
    } catch (error) {
      if (!task.signal.aborted) {
        const reason = error instanceof Error ? error.message : ''
        setNotice(reason === archiveSizeError || reason.includes('too long') ? reason : unsupported)
      }
    } finally {
      if (job.current === task) {
        job.current = null
        setWorking(false)
      }
    }
  }
  const layout = mode === 'layout'
  function input(json: boolean) {
    const label = json
      ? layout
        ? 'Preview converted Dude JSON'
        : 'Open a JSON preview'
      : 'Open Dude export'
    return (
      <label
        className={buttonVariants({
          variant: json ? 'secondary' : 'default',
          size: 'sm',
          className:
            'relative cursor-pointer overflow-hidden focus-within:outline-2 focus-within:outline-accent has-[:disabled]:opacity-50',
        })}
      >
        {json ? <FileJson size={15} aria-hidden /> : <FolderOpen size={15} aria-hidden />}
        {json ? (layout ? 'Open layout JSON' : 'Open devices JSON') : label}
        <input
          type="file"
          className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
          aria-label={label}
          accept={json ? '.json' : undefined}
          disabled={disabled || working}
          onChange={(e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (!file) return
            setNotice('')
            if (json) onJSON(file)
            else void open(file)
          }}
        />
      </label>
    )
  }
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-center gap-2 sm:justify-start">
        {input(false)}
        {input(true)}
        {working && (
          <Button type="button" variant="ghost" size="sm" onClick={() => job.current?.abort()}>
            Cancel
          </Button>
        )}
      </div>
      {(working || notice) && (
        <p role="status" className={working ? 'text-text-secondary' : 'text-warning'}>
          {working ? 'Preparing the export on this device…' : notice}
        </p>
      )}
    </div>
  )
}
