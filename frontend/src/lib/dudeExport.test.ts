/// <reference types="node" />
// @vitest-environment node
import { readFileSync } from 'node:fs'
import { gunzipSync, gzipSync } from 'node:zlib'
import { describe, expect, it } from 'vitest'
import { extractSnapshot, readExport, readSnapshot } from './dudeExport'
import expected from '@/test/fixtures/dude-layout.json'

const sample = readFileSync('src/test/fixtures/dude.tgz')
const tenant = expected.tenant
const asFile = (data: Uint8Array) => new File([new Uint8Array(data)], 'backup')
const tar = () => new Uint8Array(gunzipSync(sample))
const db = () => extractSnapshot(tar())
const load = (data: Uint8Array) => readExport(asFile(data), tenant, 'layout')

it('matches the Python converter and API for two synthetic maps without exporting private fields', async () => {
  const result = await load(sample)
  expect(result).toEqual(expected)
  expect(JSON.stringify(result)).not.toContain('OMIT_TEST_FIELD')
  expect(result.tenant).toBe(tenant)
})

it('uses the selected organization and projects only names and addresses for Bulk Add', async () => {
  const org = '00000000-0000-4000-8000-000000000002'
  expect(await readExport(asFile(sample), org, 'devices')).toEqual({
    format: 'tod-dude-v1',
    tenant: org,
    devices: expected.devices.map((d) => ({
      hostname: d.name,
      ip_address: d.ip,
    })),
  })
})

it('accepts a standalone snapshot with WAL header bytes', async () => {
  const data = db()
  data[18] = data[19] = 2
  expect(await readSnapshot(data, tenant, 'layout')).toEqual(expected)
})

describe('reject unsupported or damaged archive formats locally', () => {
  it.each([
    'broken gzip',
    'ordinary backup',
    'missing database',
    'duplicate database',
    'truncated',
    'bad checksum',
    'symbolic link',
    'wal',
    'journal',
    'trailing archive',
  ])('%s', async (reason) => {
    const raw = tar()
    const size = db().byteLength
    const end = 512 + size
    const header = raw.slice(0, 512)
    const build = (name: string, type: string) => {
      header.fill(0, 0, 100)
      header.set(new TextEncoder().encode(name))
      header[156] = type.charCodeAt(0)
      header.fill(32, 148, 156)
      const sum = header.reduce((a, b) => a + b, 0)
      header.set(new TextEncoder().encode(sum.toString(8).padStart(6, '0') + '\0 '), 148)
      return Buffer.concat([header, raw.subarray(512)])
    }
    const input = {
      'broken gzip': sample.subarray(0, sample.length - 3),
      'ordinary backup': Buffer.from('not a Dude file'),
      'missing database': gzipSync(build('other.db', '0')),
      'duplicate database': gzipSync(Buffer.concat([raw.slice(0, end), raw])),
      truncated: gzipSync(raw.slice(0, 600)),
      'bad checksum': gzipSync(raw.map((b, i) => (i === 140 ? b + 1 : b))),
      'symbolic link': gzipSync(build('dude.db', '2')),
      wal: gzipSync(Buffer.concat([raw.slice(0, end), build('dude.db-wal', '0')])),
      journal: gzipSync(Buffer.concat([raw.slice(0, end), build('dude.db-journal', '0')])),
      'trailing archive': gzipSync(Buffer.concat([raw, raw])),
    }[reason]
    await expect(load(input!)).rejects.toThrow()
  })
  it('refuses an oversized compressed file before reading it', async () => {
    const file = { size: 64 * 1024 * 1024 + 1 } as File
    await expect(readExport(file, tenant, 'layout')).rejects.toThrow(/64 MiB/)
  })
  it('bounds expansion independently of the compressed bytes', async () => {
    await expect(load(gzipSync(Buffer.alloc(64 * 1024 * 1024 + 1)))).rejects.toThrow(/64 MiB/)
  }, 10000)
  it('rejects a different SQLite schema version', async () => {
    const data = db()
    data[63] = 3
    await expect(readSnapshot(data, tenant, 'layout')).rejects.toThrow()
  })
  it('rejects an unrecognized M2 object, even with a valid database', async () => {
    const data = db()
    const i = Buffer.from(data).indexOf(Buffer.from('M2'))
    expect(i).toBeGreaterThan(100)
    data[i] = 0
    await expect(readSnapshot(data, tenant, 'layout')).rejects.toThrow()
  })
})
