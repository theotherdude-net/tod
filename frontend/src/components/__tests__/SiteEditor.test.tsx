import { afterEach, it, expect, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import userEvent from '@testing-library/user-event'
import { api } from '@/lib/api'
import { SiteEditor } from '@/components/config-editor/SiteEditor'

afterEach(() => {
  vi.restoreAllMocks()
})
it('requires review, scopes the update and sends only changed fields', async () => {
  const item = { id: 'item', name: 'Guest', system: false, enabled: true }
  vi.spyOn(api, 'get').mockImplementation(
    async (url) =>
      ({
        data: url.endsWith('/item')
          ? { values: { enabled: true, name: 'Guest' }, revision: 'rev' }
          : [item],
      }) as never,
  )
  const put = vi.spyOn(api, 'put').mockResolvedValue({ data: { verified: true } })
  render(<SiteEditor base="/example" site="Office" writable />)
  await userEvent.click(await screen.findByText('Review settings'))
  await userEvent.click(await screen.findByLabelText('Enabled'))
  await userEvent.click(screen.getByText('Review changes'))
  expect(screen.getByText(/Guest · Office/)).toBeInTheDocument()
  expect(put).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Apply to site'))
  expect(put.mock.calls[0].slice(0, 2)).toEqual([
    '/example/networks/item',
    { revision: 'rev', changes: { enabled: false } },
  ])
  expect(await screen.findByText(/Saved and verified/)).toBeInTheDocument()
})

it('requires review to create an unmanaged VLAN from an empty section', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: [] })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { verified: true } })
  render(<SiteEditor base="/new/settings" site="Example" writable />)
  await userEvent.click(await screen.findByText('Create new'))
  await userEvent.type(screen.getByLabelText('Name'), 'Guest')
  await userEvent.type(screen.getByLabelText('VLAN ID'), '123')
  await userEvent.click(screen.getByText('Review creation'))
  expect(post).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Create on site'))
  expect(post.mock.calls[0].slice(0, 2)).toEqual([
    '/new/settings/networks',
    { values: { name: 'Guest', vlanId: 123 } },
  ])
})

it('requires the exact name and sends the revision for deletion', async () => {
  const item = { id: 'rule', name: 'test', enabled: false, system: false }
  vi.spyOn(api, 'get').mockImplementation(
    async (url) =>
      ({
        data: url.endsWith('/rule')
          ? { revision: 'v1', deletable: true, values: { enabled: false } }
          : [item],
      }) as never,
  )
  const del = vi.spyOn(api, 'delete').mockResolvedValue({ data: { verified: true } })
  render(<SiteEditor base="/remove/settings" site="Lab" writable />)
  await userEvent.click(await screen.findByText('Review settings'))
  await userEvent.click(await screen.findByText('Delete…'))
  expect(screen.getByText('Delete from site')).toBeDisabled()
  await userEvent.type(screen.getByLabelText(/Type the exact name/), 'test')
  await userEvent.click(screen.getByText('Delete from site'))
  expect(del.mock.calls[0][1]?.data).toEqual({ confirm: 'rule', revision: 'v1' })
})
