import {
  archiveLimit,
  archiveSizeError,
  unsupported,
  type ImportMode,
  type LayoutFile,
  type DeviceFile,
} from './dudeFormat'

// Termination also disposes of SQLite memory. No raw archive or database crosses back to the UI.
export async function prepareDudeFile<M extends ImportMode>(
  file: File,
  tenant: string,
  mode: M,
  signal: AbortSignal,
): Promise<M extends 'layout' ? LayoutFile : DeviceFile> {
  if (file.size > archiveLimit) throw new Error(archiveSizeError)
  signal.throwIfAborted()
  const worker = new Worker(new URL('./dudeImport.worker.ts', import.meta.url), { type: 'module' })
  let timer: ReturnType<typeof setTimeout> | undefined
  let abort: () => void
  try {
    return await new Promise((resolve, reject) => {
      abort = () => reject(new DOMException('Cancelled', 'AbortError'))
      signal.addEventListener('abort', abort, { once: true })
      timer = setTimeout(
        () => reject(new Error('Conversion took too long. Try a smaller export.')),
        30000,
      )
      worker.onerror = worker.onmessageerror = () => reject(new Error(unsupported))
      worker.onmessage = ({ data }) => {
        if (
          data.result?.tenant !== tenant ||
          data.result?.format !== (mode === 'layout' ? 'tod-dude-v2' : 'tod-dude-v1')
        ) {
          reject(new Error(data.error ?? unsupported))
        } else resolve(data.result)
      }
      worker.postMessage({ file, tenant, mode })
    })
  } finally {
    worker.terminate()
    clearTimeout(timer)
    signal.removeEventListener('abort', abort!)
  }
}
