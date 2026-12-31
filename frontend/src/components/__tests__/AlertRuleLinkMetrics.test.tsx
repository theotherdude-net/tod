import userEvent from '@testing-library/user-event'
import { AxiosError, type AxiosResponse } from 'axios'
import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { AlertRulesPage } from '../alerts/AlertRulesPage'

const rules = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  preview: vi.fn(),
}))
const toast = vi.hoisted(() => vi.fn())

vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { role: 'tenant_admin', tenant_id: 'tenant-1' } }),
  isSuperAdmin: () => false,
  canWrite: () => true,
}))
vi.mock('@/components/ui/toast', () => ({ toast }))
vi.mock('@/lib/alertsApi', async () => {
  const actual = await vi.importActual<typeof import('@/lib/alertsApi')>('@/lib/alertsApi')
  return {
    ...actual,
    alertsApi: {
      ...actual.alertsApi,
      getAlertRules: rules.list,
      createAlertRule: rules.create,
      updateAlertRule: rules.update,
      previewRule: rules.preview,
      getNotificationChannels: vi.fn().mockResolvedValue([]),
    },
  }
})
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api')
  return {
    ...actual,
    sitesApi: { ...actual.sitesApi, list: vi.fn().mockResolvedValue({ sites: [] }) },
    deviceTagsApi: { ...actual.deviceTagsApi, list: vi.fn().mockResolvedValue([]) },
    deviceGroupsApi: { ...actual.deviceGroupsApi, list: vi.fn().mockResolvedValue([]) },
  }
})

const rule = (over: object) => ({
  id: 'r1', tenant_id: 'tenant-1', device_id: null, group_id: null, site_id: null, tag_id: null,
  name: 'Link Flapping', metric: 'link_flapping', operator: 'gte', threshold: 3, duration_polls: 1,
  severity: 'warning', enabled: true, is_default: true, channel_ids: [], ...over,
})
const defaults = [
  rule({}),
  rule({ id: 'r2', name: 'Link Errors Rising', metric: 'link_errors_rising' }),
  rule({ id: 'r3', name: 'Link Speed Drop', metric: 'link_speed_drop', operator: 'gte', threshold: 10 }),
  rule({ id: 'r4', name: 'High CPU Usage', metric: 'cpu_load', operator: 'gt', threshold: 90, duration_polls: 5 }),
]

// The form's selects in order: Applies to, Metric, Operator, Severity.
const METRIC = 1
const OPERATOR = 2

async function choose(select: number, option: string | RegExp) {
  screen.getAllByRole('combobox')[select].focus()
  await userEvent.keyboard('{ArrowDown}')
  await userEvent.click(await screen.findByRole('option', { name: option }))
}

async function options(select: number) {
  screen.getAllByRole('combobox')[select].focus()
  await userEvent.keyboard('{ArrowDown}')
  const names = (await screen.findAllByRole('option')).map((o) => o.textContent)
  await userEvent.keyboard('{Escape}')
  return names
}

async function newRule() {
  render(<AlertRulesPage />)
  await userEvent.click(await screen.findByRole('button', { name: /Add Rule/ }))
  await screen.findByRole('dialog')
}

beforeEach(() => {
  // Radix scrolls the focused option into view, which jsdom does not implement.
  HTMLElement.prototype.scrollIntoView ??= vi.fn()
  // Radix measures the open list, which jsdom cannot do either.
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  Object.values(rules).forEach((f) => f.mockReset())
  toast.mockReset()
  rules.list.mockResolvedValue(defaults)
  rules.preview.mockResolvedValue({ matches: 0, sampled: 0, total: 0, examples: [] })
})

it('lists the three default link rules as defaults, in words, with no way to delete them', async () => {
  render(<AlertRulesPage />)
  for (const [name, condition] of [
    ['Link Flapping', 'Link-downs in 15 minutes >= 3 for 1 check'],
    ['Link Errors Rising', 'Intervals in a row with link errors rising >= 3 for 1 check'],
    ['Link Speed Drop', 'Link speed below its 24-hour median (%) >= 10 for 1 check'],
    ['High CPU Usage', 'CPU Load (%) > 90 for 5 checks'],
  ]) {
    const row = (await screen.findByRole('button', { name: 'Edit ' + name })).closest('div')!
    expect(within(row).getByText('(default)')).toBeInTheDocument()
    expect(row).toHaveTextContent(condition)
    expect(screen.queryByRole('button', { name: 'Delete ' + name })).toBeNull()
  }
})

it('offers the three link metrics by what they measure', async () => {
  await newRule()
  const names = await options(METRIC)
  expect(names).toEqual(expect.arrayContaining([
    'Link-downs in 15 minutes',
    'Intervals in a row with link errors rising',
    'Link speed below its 24-hour median (%)',
  ]))
  expect(names).toHaveLength(10)
})

it('offers only the comparisons the server accepts for a link metric, and starts from the default', async () => {
  await newRule()
  expect(await options(OPERATOR)).toEqual(['>', '<', '>=', '<='])
  expect(screen.getByText(/poll cycles/)).toBeInTheDocument()
  await choose(METRIC, 'Link-downs in 15 minutes')
  expect(await options(OPERATOR)).toEqual(['>', '>='])
  expect(screen.getAllByRole('combobox')[OPERATOR]).toHaveTextContent('>=')
  expect(screen.getByLabelText('Threshold')).toHaveValue(3)
  // A link measure already covers 15 minutes, so the hint does not speak of poll cycles and minutes.
  expect(screen.queryByText(/poll cycles/)).toBeNull()
  expect(screen.getByText('Alert fires when the 15-minute measure passes the threshold on this many checks in a row.')).toBeInTheDocument()
  expect(screen.getByText(/worst interface/)).toHaveTextContent(
    'Measured over the last 15 minutes on the worst interface of each device.',
  )
})

it.each([
  ['>=', '0', true],
  ['>=', '-1', true],
  ['>=', '0.5', false],
  ['>', '0', false],
  ['>', '-1', true],
])('link rule %s %s: refused before it is sent = %s', async (operator, threshold, refused) => {
  rules.create.mockResolvedValue({})
  await newRule()
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Flap' } })
  await choose(METRIC, 'Link-downs in 15 minutes')
  await choose(OPERATOR, operator)
  fireEvent.change(screen.getByLabelText('Threshold'), { target: { value: threshold } })
  const said = screen.queryByText('A healthy link measures zero, so this rule would always be true. Raise the threshold.')
  const create = screen.getByRole('button', { name: 'Create' })
  if (refused) {
    expect(said).toHaveAttribute('role', 'alert')
    expect(create).toBeDisabled()
    return
  }
  expect(said).toBeNull()
  await userEvent.click(create)
  await waitFor(() => expect(rules.create).toHaveBeenCalledWith('tenant-1', expect.objectContaining({
    metric: 'link_flapping', operator: operator === '>' ? 'gt' : 'gte', threshold: Number(threshold),
  })))
})

it('starts a speed drop rule at 10 percent or more, the limit the device page uses', async () => {
  await newRule()
  await choose(METRIC, 'Link speed below its 24-hour median (%)')
  expect(screen.getAllByRole('combobox')[OPERATOR]).toHaveTextContent('>=')
  expect(screen.getByLabelText('Threshold')).toHaveValue(10)
})

it('does not offer a preview for a link metric and says where the values are', async () => {
  await newRule()
  expect(screen.getByRole('button', { name: 'Preview matches' })).toBeInTheDocument()
  await choose(METRIC, 'Link speed below its 24-hour median (%)')
  expect(screen.queryByRole('button', { name: 'Preview matches' })).toBeNull()
  expect(screen.getByText('There is no preview for link health rules. The device page shows the values.')).toBeInTheDocument()
  expect(rules.preview).not.toHaveBeenCalled()
})

it('keeps a comparison the server refuses out of an edited link rule', async () => {
  rules.list.mockResolvedValue([rule({ is_default: false, operator: 'lt', threshold: 5 })])
  render(<AlertRulesPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'Edit Link Flapping' }))
  await screen.findByRole('dialog')
  expect(screen.getByRole('alert')).toHaveTextContent('A healthy link measures zero')
  expect(screen.getByRole('button', { name: 'Update' })).toBeDisabled()
})

const refusal = (detail?: unknown) =>
  new AxiosError('Request failed with status code 422', 'ERR_BAD_REQUEST', undefined, undefined,
    detail === undefined ? undefined : { status: 422, data: { detail } } as AxiosResponse)
const ZERO = "A link health rule must not be true at zero. Use 'gt' or 'gte' with a threshold above zero, for example gte 3."

it.each([
  ['its own words', ZERO, ZERO],
  ['a list of field errors', [{ loc: ['body', 'threshold'], msg: 'Input should be a valid number' }], 'Please check your input and try again.'],
  ['no answer', undefined, 'The rule could not be saved. Try again.'],
])('when the server answers a new rule with %s, the form says so and stays open', async (_case, detail, words) => {
  rules.create.mockRejectedValue(refusal(detail))
  await newRule()
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'CPU' } })
  await userEvent.click(screen.getByRole('button', { name: 'Create' }))
  expect(await screen.findByText(words)).toHaveAttribute('role', 'alert')
  expect(screen.getByRole('dialog')).toBeInTheDocument()
})

it('says why the server refused an update', async () => {
  rules.update.mockRejectedValue(refusal('Rule target not found'))
  render(<AlertRulesPage />)
  await userEvent.click(await screen.findByRole('button', { name: 'Edit High CPU Usage' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Update' }))
  expect(await screen.findByText('Rule target not found')).toHaveAttribute('role', 'alert')
})
