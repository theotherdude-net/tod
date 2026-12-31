import { isAxiosError, type AxiosResponse } from 'axios'

/** Save the file a request answers with. A refused one arrives as a file too, so its reason is read out of it. */
export async function saveDownload(request: Promise<AxiosResponse<unknown>>, name: string, type: string) {
  let response
  try {
    response = await request
  } catch (error) {
    if (isAxiosError(error) && error.response?.data instanceof Blob) {
      const text = await error.response.data.text()
      try {
        error.response.data = JSON.parse(text)
      } catch {
        // Not from TOD, such as a proxy's own page. The status is what remains.
      }
    }
    throw error
  }
  const given = String(response.headers?.['content-disposition'] ?? '').match(/filename="?([^"]+)"?/)?.[1]
  const url = URL.createObjectURL(new Blob([response.data as BlobPart], { type }))
  Object.assign(document.createElement('a'), { href: url, download: given ?? name }).click()
  URL.revokeObjectURL(url)
}
