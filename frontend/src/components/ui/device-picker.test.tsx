import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { DevicePicker, type PickableDevice } from './device-picker'

afterEach(cleanup)
const many: PickableDevice[] = Array.from({ length: 100 }, (_, i) => ({
  id: `d${i}`, hostname: `router-${String(i).padStart(3, '0')}`, ip_address: `192.0.2.${i}`,
}))
const box = () => screen.getByRole('combobox', { name: 'Device' })
const shown = () => screen.queryAllByRole('option').map(o => o.textContent)
const setup = (props = {}) => {
  const onSubmit = vi.fn()
  const { container } = render(
    <form onSubmit={(e) => { e.preventDefault(); onSubmit(new FormData(e.currentTarget).get('device')) }}>
      <label htmlFor="d">Device</label>
      <DevicePicker id="d" name="device" devices={many} {...props} />
      <button>Save</button>
    </form>,
  )
  return { onSubmit, container, u: userEvent.setup() }
}

it('shows a short list and says how many more there are', async () => {
  const { u } = setup()
  expect(shown()).toEqual([])
  await u.click(box())
  expect(shown()).toHaveLength(8)
  expect(screen.getByText('92 more. Type part of a name or address.')).toBeInTheDocument()
})

it('finds a device by part of its name or address and hands its id to the form', async () => {
  const { u, onSubmit } = setup()
  await u.type(box(), 'ER-04')
  expect(shown()).toHaveLength(8)
  await u.type(box(), '2')
  expect(shown()).toEqual(['router-042192.0.2.42'])
  await u.keyboard('{Enter}')
  expect(box()).toHaveValue('router-042')
  expect(shown()).toEqual([])
  expect(onSubmit).not.toHaveBeenCalled()
  await u.click(screen.getByRole('button', { name: 'Save' }))
  expect(onSubmit).toHaveBeenCalledExactlyOnceWith('d42')
})

it('is worked with the arrow keys, and says which device they are on', async () => {
  const { u, onSubmit } = setup()
  await u.click(box())
  await u.keyboard('{ArrowDown}{ArrowDown}{ArrowUp}')
  const active = screen.getByRole('option', { selected: true })
  expect(active).toHaveTextContent('router-000')
  expect(box()).toHaveAttribute('aria-activedescendant', active.id)
  await u.keyboard('{ArrowDown}{Enter}')
  await u.click(screen.getByRole('button', { name: 'Save' }))
  expect(onSubmit).toHaveBeenCalledWith('d1')
})

it('puts a device at the same address first without choosing it', async () => {
  const { u, onSubmit } = setup({ address: '192.0.2.77', required: true })
  await u.click(box())
  expect(shown()[0]).toBe('router-077192.0.2.77 · same address')
  await u.click(screen.getByRole('button', { name: 'Save' }))
  expect(onSubmit).not.toHaveBeenCalled()
})

it('does not submit a name that was typed but not chosen', async () => {
  const { u, onSubmit, container } = setup()
  await u.type(box(), 'router-0')
  expect(container.querySelector('form')!.checkValidity()).toBe(false)
  await u.clear(box())
  expect(container.querySelector('form')!.checkValidity()).toBe(true)
  await u.click(screen.getByRole('button', { name: 'Save' }))
  expect(onSubmit).toHaveBeenCalledWith('')
})

it('says so when nothing matches, and Escape closes only the list', async () => {
  const outer = vi.fn()
  const { u } = setup()
  document.addEventListener('keydown', outer)
  await u.type(box(), 'zz')
  expect(screen.getByText('No device matches.')).toBeInTheDocument()
  outer.mockClear()
  await u.keyboard('{Escape}')
  expect(screen.queryByText('No device matches.')).toBeNull()
  expect(outer).not.toHaveBeenCalled()
  await u.keyboard('{Escape}')
  expect(outer).toHaveBeenCalledOnce()
  document.removeEventListener('keydown', outer)
})

it('starts with the device it was given, also when the list arrives later', async () => {
  const { rerender } = render(<DevicePicker aria-label="Device" name="device" devices={undefined} defaultValue="d3" />)
  expect(box()).toHaveValue('')
  rerender(<DevicePicker aria-label="Device" name="device" devices={many} defaultValue="d3" />)
  expect(box()).toHaveValue('router-003')
})

it('keeps a device it cannot name yet', () => {
  const { container } = render(<DevicePicker name="device" devices={undefined} defaultValue="d3" />)
  expect(container.querySelector<HTMLInputElement>('input[name=device]')!.value).toBe('d3')
})
