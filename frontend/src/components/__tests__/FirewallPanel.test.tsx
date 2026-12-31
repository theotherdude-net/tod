import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import { FirewallPanel } from '../config/FirewallPanel'

const { browse, addChange, applyChanges, execute } = vi.hoisted(() => ({
  browse: vi.fn(), addChange: vi.fn(), applyChanges: vi.fn(), execute: vi.fn(),
}))
vi.mock('@/hooks/useConfigPanel', () => ({
  useConfigBrowse: browse,
  useConfigPanel: () => ({ pendingChanges: [], applyMode: 'safe', addChange, applyChanges }),
}))
vi.mock('@/lib/configEditorApi', () => ({ configEditorApi: { execute } }))

beforeEach(() => {
  vi.clearAllMocks()
  if (!HTMLElement.prototype.scrollIntoView) {
    HTMLElement.prototype.scrollIntoView = vi.fn()
    onTestFinished(() => { Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView') })
  }
})

const common = {
  'src-address': '192.0.2.0/24', 'dst-address': '198.51.100.8', 'src-port': '2055', 'dst-port': '9191',
}
const forms = [
  {
    name: 'Filter', path: '/ip/firewall/filter', add: 'Add Rule',
    defaults: ['input', 'accept'], chain: 'forward', action: 'log',
    extra: { 'in-interface': 'ether1', 'out-interface': 'ether2' },
    labels: ['In Interface', 'Out Interface'],
    create: 'Add accept rule on input chain', edit: 'Edit filter rule *4',
  },
  {
    name: 'NAT', path: '/ip/firewall/nat', add: 'Add NAT Rule',
    defaults: ['srcnat', 'masquerade'], chain: 'dstnat', action: 'dst-nat',
    extra: { 'to-addresses': '203.0.113.9', 'to-ports': '1024' },
    labels: ['To Addresses', 'To Ports'],
    create: 'Add masquerade NAT rule on srcnat chain', edit: 'Edit NAT rule *4',
  },
]

describe.each(forms)('$name rule', form => {
  const initial = {
    chain: form.chain, action: form.action, protocol: 'udp', ...common, ...form.extra, comment: 'Fixture', disabled: 'true',
  }

  async function open(edit = false) {
    const user = userEvent.setup()
    browse.mockImplementation((_tenant, _device, path) => ({
      entries: path === form.path ? [{ '.id': '*4', ...initial }] : [],
    }))
    render(<FirewallPanel tenantId="tenant" deviceId="device" active />)
    if (form.name === 'NAT') await user.click(screen.getByRole('button', { name: 'NAT Rules' }))
    const opener = edit
      ? within(screen.getByRole('row', { name: /Fixture/ })).getByRole('button')
      : screen.getByRole('button', { name: form.add })
    opener.focus()
    await user.keyboard('[Enter]')
    if (edit) {
      const menu = await screen.findByRole('menuitem', { name: 'Edit' })
      menu.focus()
      await user.keyboard('[Enter]')
    }
    const title = `${edit ? 'Edit' : 'Add'} ${form.name} Rule`
    const dialog = await screen.findByRole('dialog', { name: title })
    return { user, opener, dialog, fields: within(dialog) }
  }

  it('starts with empty match fields, validates both addresses and ports, and stages only supplied values', async () => {
    const { user, dialog, fields } = await open()
    expect(fields.getAllByRole('combobox').map(x => x.textContent)).toEqual([...form.defaults, 'any'])
    const inputs = fields.getAllByRole('textbox')
    expect(inputs).toHaveLength(7)
    for (const input of inputs) expect(input).toHaveValue('')
    const check = fields.getByRole('checkbox', { name: 'Create rule in disabled state' })
    expect(check).not.toBeChecked()
    const stage = fields.getByRole('button', { name: 'Add to Changes' })
    for (const [i, value] of ['192.0.2.1/33', 'invalid', '65536', '9-1'].entries()) {
      fireEvent.change(inputs[i], { target: { value } })
      await user.click(stage)
      expect(addChange).not.toHaveBeenCalled()
      expect(dialog).toBeVisible()
      await user.clear(inputs[i])
    }
    const properties = { ...common, ...form.extra }
    Object.values(properties).forEach((value, i) => fireEvent.change(inputs[i], { target: { value } }))
    await user.click(stage)
    expect(addChange).toHaveBeenCalledExactlyOnceWith({
      operation: 'add', path: form.path, entryId: undefined, description: form.create,
      properties: { chain: form.defaults[0], action: form.defaults[1], ...properties },
    })
    expect(applyChanges).not.toHaveBeenCalled()
    expect(dialog).not.toBeInTheDocument()
  })

  it('loads the right row and stages edits against its original ID', async () => {
    const { user, fields } = await open(true)
    expect(fields.getAllByRole('combobox').map(x => x.textContent)).toEqual([form.chain, form.action, 'udp'])
    const inputs = fields.getAllByRole('textbox')
    expect(inputs.map(x => (x as HTMLInputElement).value)).toEqual([...Object.values(common), ...Object.values(form.extra), 'Fixture'])
    expect(fields.getByRole('checkbox')).toBeChecked()
    await user.type(inputs[6], ' updated')
    await user.click(fields.getByRole('button', { name: 'Update in Changes' }))
    expect(addChange).toHaveBeenCalledExactlyOnceWith({
      operation: 'set', path: form.path, entryId: '*4', description: form.edit,
      properties: { ...initial, comment: 'Fixture updated' },
    })
    expect(applyChanges).not.toHaveBeenCalled()
  })

  it.each([false, true])('discards unsent edits and returns focus to the opener (editing %s)', async edit => {
    const { user, dialog, fields, opener } = await open(edit)
    await user.type(fields.getAllByRole('textbox')[6], ' draft')
    if (edit) await user.click(fields.getByRole('button', { name: 'Cancel' }))
    else await user.keyboard('[Escape]')
    await waitFor(() => expect(opener).toHaveFocus())
    expect(dialog).not.toBeInTheDocument()
    expect(addChange).not.toHaveBeenCalled()
    expect(applyChanges).not.toHaveBeenCalled()
  })

  it.each([false, true])('names every field with its visible label (editing %s)', async edit => {
    const { fields } = await open(edit)
    const controls = [...fields.getAllByRole('combobox'), ...fields.getAllByRole('textbox'), fields.getByRole('checkbox')]
    const labels = [
      'Chain *', 'Action *', 'Protocol', 'Src Address', 'Dst Address', 'Src Port', 'Dst Port',
      ...form.labels, 'Comment', 'Create rule in disabled state',
    ]
    expect(controls).toHaveLength(labels.length)
    for (const [i, label] of labels.entries()) {
      expect.soft(controls[i]).toHaveAccessibleName(label)
      expect.soft(fields.queryByLabelText(label)).toBe(controls[i])
    }
  })

  it('keeps each actions menu with its displayed rule after a refresh changes the order', async () => {
    const user = userEvent.setup()
    const first = { '.id': '*9', ...initial, comment: 'First' }
    const second = { '.id': '*6', ...initial, comment: 'Second' }
    let rows = [first, second]
    browse.mockImplementation((_tenant, _device, path) => ({ entries: path === form.path ? rows : [] }))
    const panel = () => <FirewallPanel tenantId="tenant" deviceId="device" active />
    const view = render(panel())
    if (form.name === 'NAT') await user.click(screen.getByRole('button', { name: 'NAT Rules' }))
    const kind = form.name === 'Filter' ? 'filter' : 'NAT'
    const menu = (n: number) => screen.getByRole('button', { name: `Actions for ${kind} rule ${n}` })
    expect(screen.getByText('First').closest('tr')).toContainElement(menu(1))
    expect(screen.getByText('Second').closest('tr')).toContainElement(menu(2))
    menu(2).focus()
    await user.keyboard('[Enter]')
    expect(await screen.findByRole('menuitem', { name: 'Edit' })).toBeVisible()
    await user.keyboard('[Escape]')
    await waitFor(() => expect(menu(2)).toHaveFocus())

    rows = [second, first]
    view.rerender(panel())
    expect(screen.getByText('Second').closest('tr')).toContainElement(menu(1))
    expect(screen.getByText('First').closest('tr')).toContainElement(menu(2))
    menu(1).focus()
    await user.keyboard('[Enter]')
    const edit = await screen.findByRole('menuitem', { name: 'Edit' })
    edit.focus()
    await user.keyboard('[Enter]')
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByLabelText('Comment')).toHaveValue('Second')
    await user.keyboard('[Escape]')
    await waitFor(() => expect(menu(1)).toHaveFocus())
    expect(addChange).not.toHaveBeenCalled()
    expect(applyChanges).not.toHaveBeenCalled()
    expect(execute).not.toHaveBeenCalled()
  })
})
