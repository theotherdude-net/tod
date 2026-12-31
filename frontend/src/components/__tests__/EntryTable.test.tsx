import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { EntryTable } from '../config-editor/EntryTable'

vi.mock('@/lib/auth', () => ({ useAuth: () => ({ user: {} }), canWrite: vi.fn(() => true) }))
import { canWrite } from '@/lib/auth'

afterEach(cleanup)

const first = { '.id': '*1', name: 'ether1', mtu: '1500' }
const props = { currentPath: '/interface/ethernet', error: null, isLoading: false,
  onEdit: vi.fn(), onDelete: vi.fn(), onAdd: vi.fn(), onRetry: vi.fn() }

it('shows all fields for one entry without disclosing the internal id', () => {
  render(<EntryTable {...props} entries={[first]} />)
  expect(screen.getByText('1500')).toBeInTheDocument()
  expect(screen.queryByText('*1')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Edit ether1' }))
  expect(props.onEdit).toHaveBeenCalledWith(first)
})

it('expands fields specific to a later row and respects read-only access', () => {
  vi.mocked(canWrite).mockReturnValue(false)
  render(<EntryTable {...props} entries={[first, { name: 'ether2', mac: 'unique-value' }]} />)
  expect(screen.queryByText('unique-value')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'ether2' }))
  expect(screen.getByText('unique-value')).toBeInTheDocument()
  expect(screen.queryByText('1500')).toBeNull()
  expect(screen.queryByRole('button', { name: /Edit|Delete|^Add$/ })).toBeNull()
})
