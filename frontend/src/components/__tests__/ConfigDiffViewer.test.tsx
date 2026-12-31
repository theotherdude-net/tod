import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { ConfigDiffViewer } from '@/components/config/ConfigDiffViewer'
import { configApi } from '@/lib/api'
import * as diff from 'diff'
import { highlighter } from '@git-diff-view/lowlight'

vi.mock('diff', { spy: true })
vi.mock('@/lib/api', () => ({ configApi: { getExportText: vi.fn() } }))

beforeEach(() => {
  // jsdom lacks the text metrics used by the real renderer for column widths.
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    measureText: (text: string) => ({ width: text.length * 8 }),
  } as CanvasRenderingContext2D)
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.mocked(configApi.getExportText).mockReset()
})

function compare(before: string, after: string) {
  vi.mocked(configApi.getExportText).mockImplementation(async (_, __, sha) =>
    sha === 'old' ? before : after,
  )
  return render(
    <ConfigDiffViewer tenantId="tenant" deviceId="device" oldSha="old" newSha="new"
      oldDate="2026-01-01" newDate="2026-01-02" isEncrypted />,
  )
}

it.each([
  ['replacement', 'head\nnorth\ntail\n', 'head\nsouth\ntail\n', ['north', 'south']],
  ['addition to empty export', '', 'south\n', ['south']],
  ['deletion to empty export', 'north\n', '', ['north']],
] as const)('shows %s in both modes without refetching', async (_, before, after, expected) => {
  const { container } = compare(before, after)
  for (const mode of ['Split', 'Unified']) {
    const button = screen.getByRole('button', { name: mode })
    fireEvent.click(button)
    await waitFor(() => {
      for (const line of expected) expect(container).toHaveTextContent(line)
    })
    expect(button).toHaveAttribute('aria-pressed', 'true')
  }
  expect(configApi.getExportText).toHaveBeenCalledTimes(2)
  for (const sha of ['old', 'new']) {
    expect(configApi.getExportText).toHaveBeenCalledWith('tenant', 'device', sha)
  }
})

it.each(['', 'same\n'])('distinguishes identical exports from failed reads (%j)', async text => {
  compare(text, text)
  expect(await screen.findByText('No configuration changes.')).toBeVisible()
})

it('reports an interrupted comparison without claiming the exports match', async () => {
  // The timeout overload can return undefined, unlike the final unbounded overload.
  type BoundedPatch = (...args: Parameters<typeof diff.createPatch>) => string | undefined
  vi.mocked<BoundedPatch>(diff.createPatch).mockReturnValueOnce(undefined)
  compare('north', 'south')
  expect(await screen.findByText(/comparison took too long/i)).toBeVisible()
})

it('keeps a failed download distinct from an empty export', async () => {
  vi.mocked(configApi.getExportText).mockRejectedValueOnce(new Error('unavailable'))
  compare('', 'south')
  expect(await screen.findByText('Unable to load backup contents.')).toBeVisible()
})

it('colours RouterOS without carrying every other language', async () => {
  const { container } = compare('/ip address add disabled=no\n', '/ip address add disabled=yes\n')
  await waitFor(() => expect(container.querySelector('[class*="hljs-"]')).not.toBeNull())
  // The view defines the small Vue grammar itself.
  expect(highlighter.getHighlighterEngine().listLanguages()).toEqual(['routeros', 'vue'])
})
