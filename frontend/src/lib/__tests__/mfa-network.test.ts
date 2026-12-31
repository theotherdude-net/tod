import { afterEach, expect, it } from 'vitest'
import { AxiosError } from 'axios'
import { api } from '../api'

const adapter = api.defaults.adapter
afterEach(() => { api.defaults.adapter = adapter })

it.each(['mfa/finish', 'mfa/manage'])('never refreshes and retries a one-use %s submission', async path => {
  const requests: string[] = []
  api.defaults.adapter = async config => {
    requests.push(config.url!)
    throw new AxiosError('Rejected', undefined, config, {}, {
      config, status: 401, data: {}, headers: {}, statusText: 'Unauthorized',
    })
  }
  const url = '/api/auth/' + path
  await expect(api.post(url, {})).rejects.toThrow('Rejected')
  expect(requests).toEqual([url])
})
