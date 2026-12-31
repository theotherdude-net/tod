import { expect, it, vi } from 'vitest'
import { StrictMode, useState } from 'react'
import userEvent from '@testing-library/user-event'
import { act, fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'

/** A row menu whose item opens a dialog, as the firewall, interface and certificate tables do. */
function RowMenu() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger>Actions</DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem onClick={() => setOpen(true)}>Edit</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {open && (
        <Dialog open onOpenChange={(next) => !next && setOpen(false)}>
          <DialogContent>
            <DialogTitle>Edit rule</DialogTitle>
            <DialogDescription>Change the rule.</DialogDescription>
            <input aria-label="Name" autoFocus />
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}

it('returns focus to the menu button when a dialog opened from a menu item closes', async () => {
  const user = userEvent.setup()
  render(<RowMenu />)
  await user.click(screen.getByRole('button', { name: 'Actions' }))
  await user.click(await screen.findByRole('menuitem', { name: 'Edit' }))
  expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveFocus()
  await user.keyboard('{Escape}')
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Actions' })).toHaveFocus())
})

/** A confirmation whose safe button takes focus as it opens, as the Checks delete confirmation does. */
function Confirm() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button onClick={() => setOpen(true)}>Delete dns</button>
      {open && (
        <Dialog open onOpenChange={(next) => !next && setOpen(false)}>
          <DialogContent>
            <DialogTitle>Delete check</DialogTitle>
            <DialogDescription>It cannot be undone.</DialogDescription>
            <button autoFocus onClick={() => setOpen(false)}>Cancel</button>
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}

// Strict mode runs each effect twice in a development build. The second run comes after the
// dialog's own button has taken focus, so it must not replace what the first run saw.
it.each([['a plain render', false], ['strict mode', true]])('returns focus to the opener of a dialog whose button takes focus, in %s', async (_name, strict) => {
  const user = userEvent.setup()
  render(strict ? <StrictMode><Confirm /></StrictMode> : <Confirm />)
  await user.click(screen.getByRole('button', { name: 'Delete dns' }))
  expect(await screen.findByRole('button', { name: 'Cancel' })).toHaveFocus()
  await user.keyboard('{Escape}')
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Delete dns' })).toHaveFocus())
})

/** Both warnings on a device share one dialog even while it is closed. */
function SharedDialog({ first = true, onClose }: { first?: boolean; onClose?: (event: Event) => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      {first && <button onClick={() => setOpen(true)}>First</button>}
      <button onClick={() => setOpen(true)}>Second</button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent onCloseAutoFocus={onClose}>
          <DialogTitle>Confirm</DialogTitle>
          <DialogDescription>Check the change.</DialogDescription>
          <button autoFocus onClick={() => setOpen(false)}>Cancel</button>
        </DialogContent>
      </Dialog>
    </>
  )
}

it.each([['First', 'Second'], ['Second', 'First']])('uses the current opener after starting at %s', async (first, second) => {
  const user = userEvent.setup()
  render(<StrictMode><SharedDialog /></StrictMode>)
  for (const name of [first, second, first]) {
    const button = screen.getByRole('button', { name })
    await user.click(button)
    expect(await screen.findByRole('button', { name: 'Cancel' })).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(button).toHaveFocus())
  }
})

it('respects the caller’s choice of where to put focus', async () => {
  const user = userEvent.setup()
  const restore = vi.fn((event: Event) => {
    event.preventDefault()
    destination.focus()
  })
  render(<SharedDialog onClose={restore} />)
  const destination = screen.getByRole('button', { name: 'Second' })
  await user.click(screen.getByRole('button', { name: 'First' }))
  await user.keyboard('{Escape}')
  await waitFor(() => expect(destination).toHaveFocus())
  expect(restore).toHaveBeenCalledTimes(1)
})

it('does not try to focus an opener that has left the page', async () => {
  const user = userEvent.setup()
  const closed = vi.fn()
  const view = render(<SharedDialog onClose={closed} />)
  const original = screen.getByRole('button', { name: 'First' })
  await user.click(original)
  const focus = vi.spyOn(original, 'focus')
  view.rerender(<SharedDialog first={false} onClose={closed} />)
  expect(original.isConnected).toBe(false)
  await user.keyboard('{Escape}')
  await waitFor(() => expect(closed).toHaveBeenCalledTimes(1))
  expect(focus).not.toHaveBeenCalled()
  focus.mockRestore()
})

it('does not forget the new opener if a second dialog opens before close autofocus runs', async () => {
  const user = userEvent.setup()
  const closed = vi.fn()
  render(<SharedDialog onClose={closed} />)
  const second = screen.getByRole('button', { name: 'Second' })
  await user.click(screen.getByRole('button', { name: 'First' }))
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  act(() => second.focus())
  fireEvent.click(second)
  await waitFor(() => expect(closed).toHaveBeenCalledTimes(1))
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus()
  await user.keyboard('{Escape}')
  await waitFor(() => expect(second).toHaveFocus())
  expect(closed).toHaveBeenCalledTimes(2)
})
