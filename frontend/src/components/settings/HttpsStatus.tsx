import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { SettingsRow } from './SettingsParts'

const route = '/api/system-health/https'
const configure = 'Set the HTTPS address during server setup.'
const retry = 'The test couldn’t finish. Try again.'
type Result = { url: string | null; status: string; expires: string | null }

function describe(result: Result, address: string) {
  if (!result.url || result.status === 'unconfigured') return configure
  if (result.url !== address) return 'The server address changed. Reload Settings.'
  switch (result.status) {
    case 'ready': {
      if (!result.expires) return retry
      const date = new Date(result.expires).toLocaleDateString('en-GB', {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
        timeZone: 'UTC',
      })
      return 'HTTPS is ready. The certificate expires on ' + date + ' (UTC).'
    }
    case 'certificate':
      return 'Check the certificate’s name, dates and chain of trust.'
    case 'unreachable':
      return 'The server couldn’t connect. Check DNS and access to port 443.'
    case 'timeout':
      return 'The connection timed out. Check the route from the server.'
    case 'busy':
      return 'A test is already in progress.'
    case 'unexpected':
      return 'TOD didn’t get the expected response. Check the reverse proxy and TOD version.'
    default:
      return retry
  }
}

export function HttpsStatus() {
  const address = useQuery({
    queryKey: ['installation-https'],
    queryFn: async () => (await api.get<{ url: string | null }>(route)).data,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const [testing, setTesting] = useState(false)
  const [message, setMessage] = useState('')
  const url = address.data?.url

  async function test() {
    if (!url || testing) return
    if (!navigator.onLine) {
      setMessage('You’re offline. Reconnect and choose Test HTTPS again.')
      return
    }
    setTesting(true)
    setMessage('')
    try {
      const reply = await api.post<Result>(route + '/test', undefined, {
        timeout: 10000,
      })
      setMessage(describe(reply.data, url))
    } catch {
      setMessage(retry)
    } finally {
      setTesting(false)
    }
  }

  if (address.isError)
    return (
      <SettingsRow title="HTTPS" about="TOD couldn’t read the server address.">
        <Button variant="secondary" onClick={() => void address.refetch()}>
          Retry
        </Button>
      </SettingsRow>
    )
  if (!url)
    return (
      <SettingsRow
        title="HTTPS"
        about={address.isPending ? 'Reading the server address…' : configure}
      />
    )
  return (
    <SettingsRow
      title="HTTPS"
      about={
        <>
          <p>{url}</p>
          <p role="status">{testing ? 'Checking the certificate and TOD response…' : message}</p>
        </>
      }
    >
      <Button type="button" variant="secondary" onClick={() => void test()} disabled={testing}>
        Test HTTPS
      </Button>
    </SettingsRow>
  )
}
