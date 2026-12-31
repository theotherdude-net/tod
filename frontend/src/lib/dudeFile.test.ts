import { afterEach, expect, it, vi } from 'vitest'
import { prepareDudeFile } from './dudeFile'

const fixture = new File(['example'], 'backup')
const setup = () => {
  const worker = { terminate: vi.fn(), postMessage: vi.fn(), onmessage: vi.fn(), onerror: vi.fn() }
  vi.stubGlobal(
    'Worker',
    class {
      constructor() {
        return worker
      }
    },
  )
  return worker
}
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('converts only on demand and closes the worker on completion', async () => {
  const worker = setup()
  const job = prepareDudeFile(fixture, 'org', 'layout', new AbortController().signal)
  expect(worker.postMessage).toHaveBeenCalledWith({ file: fixture, tenant: 'org', mode: 'layout' })
  worker.onmessage({ data: { result: { format: 'tod-dude-v2', tenant: 'org' } } })
  await expect(job).resolves.toMatchObject({ format: 'tod-dude-v2' })
  expect(worker.terminate).toHaveBeenCalledOnce()
})
it('discards work on an organization change', async () => {
  const worker = setup()
  const controller = new AbortController()
  const job = prepareDudeFile(fixture, 'org', 'layout', controller.signal)
  controller.abort()
  await expect(job).rejects.toMatchObject({ name: 'AbortError' })
  expect(worker.terminate).toHaveBeenCalledOnce()
})
it('times out a stalled conversion', async () => {
  vi.useFakeTimers()
  const worker = setup()
  const job = prepareDudeFile(fixture, 'org', 'devices', new AbortController().signal)
  vi.advanceTimersByTime(31000)
  await expect(job).rejects.toThrow(/too long/)
  expect(worker.terminate).toHaveBeenCalledOnce()
})
it('does not start a worker for an oversized archive', async () => {
  const worker = setup()
  await expect(
    prepareDudeFile(
      { size: 64 * 1024 * 1024 + 1 } as File,
      'org',
      'layout',
      new AbortController().signal,
    ),
  ).rejects.toThrow(/64 MiB/)
  expect(worker.postMessage).not.toHaveBeenCalled()
})
