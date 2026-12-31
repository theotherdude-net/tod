import { AxiosError, type AxiosResponse } from 'axios'
import { expect, it } from 'vitest'
import { getAuthErrorMessage } from './errors'

it('says that the address is the problem when the server refuses its form', () => {
  const response = { status: 422, data: { detail: [{ loc: ['body', 'email'], msg: 'value is not a valid email address' }] } }
  expect(getAuthErrorMessage(new AxiosError('x', '422', undefined, null, response as AxiosResponse)))
    .toBe('Enter a valid email address.')
})
