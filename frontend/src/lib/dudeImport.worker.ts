import { readExport } from './dudeExport'
import { archiveSizeError, unsupported, type ImportMode } from './dudeFormat'

self.onmessage = async ({
  data,
}: MessageEvent<{ file: File; tenant: string; mode: ImportMode }>) => {
  try {
    const result = await readExport(data.file, data.tenant, data.mode)
    self.postMessage({ result })
  } catch (error) {
    // Do not expose parser diagnostics, field contents or archive member names.
    self.postMessage({
      error:
        error instanceof Error && error.message === archiveSizeError
          ? archiveSizeError
          : unsupported,
    })
  }
}
