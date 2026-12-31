import { expect, it } from 'vitest'
import { counted } from '@/lib/utils'

it('writes one thing in the singular and any other number in the plural', () => {
  expect(counted(1, 'device', 'devices')).toBe('1 device')
  expect(counted(0, 'device', 'devices')).toBe('0 devices')
  expect(counted(2, 'active alert', 'active alerts')).toBe('2 active alerts')
  expect(counted(1200, 'device', 'devices')).toBe('1,200 devices')
})
