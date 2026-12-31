import { expect } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

export async function checkWarning(opener: HTMLElement, title: string, message: string) {
  const user = userEvent.setup()
  for (const action of ['Escape', 'Cancel']) {
    opener.focus()
    await user.keyboard('[Enter]')
    const dialog = await screen.findByRole('dialog', { name: title })
    expect(within(dialog).getByText(message)).toBeVisible()
    expect(dialog).toHaveAccessibleDescription(message)
    if (action === 'Escape') await user.keyboard('[Escape]')
    else await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(opener).toHaveFocus())
    expect(dialog).not.toBeInTheDocument()
  }
}
