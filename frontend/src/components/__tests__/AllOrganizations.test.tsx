import { expect, it, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { AlertRulesPage } from '../alerts/AlertRulesPage'
import { TemplatesPage } from '../templates/TemplatesPage'

vi.mock('@/lib/auth', () => ({
  useAuth: () => ({ user: { role: 'super_admin' } }),
  isSuperAdmin: () => true,
  canWrite: () => true,
}))

it.each([
  ['templates', TemplatesPage],
  ['rules and notification channels', AlertRulesPage],
] as const)('asks for an organization before showing %s', (label, Page) => {
  render(<Page />)
  expect(screen.getByText(/Select an organization in the header/)).toHaveTextContent(label)
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(screen.queryByText(/No templates created/)).toBeNull()
})
