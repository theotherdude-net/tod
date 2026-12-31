import { expect, it, vi, afterEach } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ConfirmationHost } from '../ui/ConfirmationHost'
import { confirmAction } from '../ui/confirm-action'
import { checkCommandBlocked } from '@/lib/commandPolicy'
import { devicesApi, type DeviceListResponse } from '@/lib/api'
import { routerTargets } from '@/lib/routerTargets'
import { formatUptime } from '@/lib/utils'

let url = '/'
vi.mock('@tanstack/react-router', () => ({ useRouterState: () => url }))
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('requires the exact destructive target and cancels on navigation', async () => {
  const user = userEvent.setup()
  const host = render(<ConfirmationHost />)
  let decision!: Promise<boolean>
  act(() => {
    decision = confirmAction('Remove organization?', 'East', 'Remove')
  })
  expect(await confirmAction('Competing confirmation')).toBe(false)
  const remove = screen.getByRole('button', { name: 'Remove' })
  await user.type(screen.getByRole('textbox'), 'east')
  expect(remove).toBeDisabled()
  await user.clear(screen.getByRole('textbox'))
  await user.type(screen.getByRole('textbox'), 'East')
  await user.click(remove)
  expect(await decision).toBe(true)
  act(() => {
    decision = confirmAction('Discard changes?')
  })
  url = '/devices'
  host.rerender(<ConfirmationHost />)
  expect(await decision).toBe(false)
})

it('reads subsequent target pages and excludes foreign device types', async () => {
  const page = (id: string, device_type: string) =>
    ({ items: [{ id, device_type }], total: 2 }) as DeviceListResponse
  const list = vi
    .spyOn(devicesApi, 'list')
    .mockResolvedValueOnce(page('a', 'snmp'))
    .mockResolvedValueOnce(page('b', 'routeros'))
  expect(await routerTargets('east', new AbortController().signal)).toEqual([
    { id: 'b', device_type: 'routeros' },
  ])
  expect(list).toHaveBeenLastCalledWith(
    'east',
    expect.objectContaining({ page: 2, device_type: 'routeros' }),
  )
})

it('uses the same policy for spaced and slash-separated paths', () => {
  expect(checkCommandBlocked('/system reboot')).toBeTruthy()
  expect(checkCommandBlocked(' /SYSTEM/reboot ')).toBeTruthy()
  expect(checkCommandBlocked('/system resource print')).toBeNull()
})

it('distinguishes zero uptime from missing uptime', () => {
  expect(formatUptime(0)).toBe('0m')
  expect(formatUptime(null)).toBe('—')
})

it('rejects an unstable selection instead of repeating a target across pages', async () => {
  const page = { items: [{ id: 'a', device_type: 'routeros' }], total: 2 } as DeviceListResponse
  vi.spyOn(devicesApi, 'list').mockResolvedValueOnce(page).mockResolvedValueOnce(page)
  await expect(routerTargets('east', new AbortController().signal)).rejects.toThrow('Inventory changed')
})

it('keeps theme names accessible without using header space for text', async () => {
  vi.resetModules()
  vi.stubGlobal("localStorage", { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() })
  const { Appearance } = await import('../layout/Appearance')
  render(<Appearance />)
  for (const name of ['Beacon · light', 'Sonar · dark']) {
    const control = screen.getByRole('button', { name })
    expect(control).toHaveAttribute('title', name)
    expect(control.textContent).toBe('')
    await userEvent.click(control)
    expect(control).toHaveAttribute('aria-pressed', 'true')
  }
})
