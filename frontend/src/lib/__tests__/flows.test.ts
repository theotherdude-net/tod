import { expect, it } from 'vitest'
import { coverageLines, formatBytes, groupLabel, lossReason, type Coverage } from '@/lib/flows'
import { flowCommands } from '@/lib/routerSetup'

const base: Coverage = {
  exporter: 'd1', version: 'ipfix', rate: null, rate_source: '', last_seen: '2026-12-24T12:00:00Z',
  first: '2026-12-24T11:00:00Z', last: '2026-12-24T11:59:00Z', total_bytes: 5000, other_bytes: 0,
  missing_packets: 0, missing_flows: 0, awaiting_template: 0, unusable: 0, datagrams: 9,
  interface: null, compared_with_interface_counter: { ratio: null, reason: 'Interface names are not linked to flow interface numbers.' },
}

it('says how complete an answer is and never more than the reply says', () => {
  expect(coverageLines(null)).toEqual([
    { text: 'This device sent no flows in this window. That is different from zero traffic.' },
  ])
  expect(coverageLines(base).map((l) => l.text)).toEqual([
    'Sampling rate unknown. Bytes are as sent.',
    'Traffic forwarded in hardware may be missing.',
  ])
  expect(coverageLines({ ...base, rate_source: 'unsampled' })[0].text).toBe('The exporter reports no sampling.')
  expect(coverageLines({ ...base, rate: 1, rate_source: 'unsampled' })[0].text).toBe('The exporter reports no sampling.')
  expect(coverageLines({ ...base, rate: 1000, rate_source: 'exporter' })[0].text).toBe('The Estimated column is scaled up from 1 in 1,000 sampling.')
  expect(coverageLines({ ...base, rate: 1.5, rate_source: 'exporter' })[0].text).toBe('The Estimated column is scaled up from 1 in 1.5 sampling.')
  const lossy = coverageLines({ ...base, missing_flows: 12, missing_packets: 3, awaiting_template: 1, other_bytes: 2048 })
  expect(lossy.map((l) => [l.text, !!l.warn])).toEqual([
    ['Sampling rate unknown. Bytes are as sent.', false],
    ['Lost in this window: 12 flow records, 3 export packets. 1 data set arrived before its template.', true],
    ['2.0 KiB in smaller conversations is not listed.', false],
    ['Traffic forwarded in hardware may be missing.', false],
  ])
  expect(coverageLines({ ...base, other_bytes: 2048, other_bytes_estimated: 20480 })[1].text).toBe(
    '2.0 KiB as sent (20.0 KiB estimated) in smaller conversations is not listed.',
  )
  for (const none of [null, 0, undefined])
    expect(coverageLines({ ...base, other_bytes: 2048, other_bytes_estimated: none })[1].text).toBe(
      '2.0 KiB in smaller conversations is not listed.',
    )
  expect(coverageLines({ ...base, awaiting_template: 2 })[1].text).toBe('2 data sets arrived before their template.')
  // The ratio appears only when the server gives one.
  const compared = coverageLines({ ...base, compared_with_interface_counter: { ratio: 0.42, reason: null } })
  expect(compared.at(-2)).toEqual({
    text: 'Flows account for 42% of the interface counter in this window. That is lower than the interface counter.',
    warn: true,
  })
  // More than 5% either way is marked, in words. Inside that, the plain sentence.
  const ratio = (r: number) => coverageLines({ ...base, compared_with_interface_counter: { ratio: r, reason: null } }).at(-2)
  expect(ratio(1.3)).toEqual({
    text: 'Flows account for 130% of the interface counter in this window. That is higher than the interface counter.',
    warn: true,
  })
  for (const near of [0.95, 0.98, 1, 1.05])
    expect(ratio(near)).toEqual({
      text: 'Flows account for ' + Math.round(near * 100) + '% of the interface counter in this window.',
      warn: false,
    })
  // An applied interface with no ratio gives the server's reason. Without an interface the reason is not about this answer.
  const restarted = { ratio: null, reason: 'The interface counter restarted in this window.' }
  expect(coverageLines({ ...base, interface: { index: 2, name: 'ether1' }, compared_with_interface_counter: restarted }).at(-2)).toEqual({
    text: 'Not compared with the interface counter: The interface counter restarted in this window.',
  })
  expect(coverageLines({ ...base, compared_with_interface_counter: restarted })).toHaveLength(2)
})

it('formats bytes and labels a group', () => {
  expect([0, 999, 1024, 1536, 1048576, 5 * 2 ** 30, 3 * 2 ** 40].map(formatBytes)).toEqual([
    '0 B', '999 B', '1.0 KiB', '1.5 KiB', '1.0 MiB', '5.0 GiB', '3.0 TiB',
  ])
  expect(groupLabel('source', { src: '198.51.100.7' })).toBe('198.51.100.7')
  expect(groupLabel('conversation', { src: '198.51.100.7', dst: '2001:db8::1', proto: 6, service_port: 443 })).toBe(
    '198.51.100.7 → 2001:db8::1 · TCP 443',
  )
  expect(groupLabel('conversation', { src: '198.51.100.7', dst: '203.0.113.1', proto: 1, service_port: 0 })).toBe(
    '198.51.100.7 → 203.0.113.1 · ICMP',
  )
  // A name taken from the port number is a guess and says so.
  expect(groupLabel('application', { app: 'https', app_source: 'port', proto: 6, service_port: 443 })).toBe('https (by port) · TCP 443')
  expect(groupLabel('application', { app: 'bittorrent', app_source: 'exporter', proto: 6, service_port: 6881 })).toBe('bittorrent · TCP 6881')
  expect(groupLabel('application', { app: '', app_source: '', proto: 17, service_port: 40000 })).toBe('UDP 40000')
  expect(groupLabel('application', { app: '', app_source: '', proto: 47, service_port: 0 })).toBe('Protocol 47')
})

it('builds flow export commands with a one-minute timeout', () => {
  expect(flowCommands('192.0.2.10', 2055)).toEqual([
    '/ip traffic-flow set enabled=yes interfaces=all active-flow-timeout=1m inactive-flow-timeout=15s',
    '/ip traffic-flow target add dst-address=192.0.2.10 port=2055 version=ipfix v9-template-refresh=20 v9-template-timeout=1m',
  ])
  expect(flowCommands('192.0.2.10; /system reset', 2055)).toBeNull()
  expect(flowCommands('192.0.2.10', 0)).toBeNull()
})

it('puts every loss reason in words and shows an unknown code as it is', () => {
  expect(
    ['rate_limit', 'byte_limit', 'overload', 'invalid', 'unsupported_inform', 'key_share', 'key_table', 'stale', 'publish_failed', 'storage_limit'].map(lossReason),
  ).toEqual([
    'This sender went over its rate limit',
    'Too much data a second from this organization',
    'The collector was busy',
    'Could not be read',
    'SNMP informs are not supported',
    'Detail dropped: this exporter reached its share of conversations',
    'Detail dropped: the collector\'s conversation table was full',
    'Arrived after the assignment changed',
    'Could not be passed on for storage',
    'Removed at the storage limit',
  ])
  expect(lossReason('something_new')).toBe('something_new')
  expect(lossReason('toString')).toBe('toString')
})
