import { createHash } from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { packages } from '../../../build/pollerPackages'

const name = 'TOD-Agent-V10-linux-x64.run'
let dir: string
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tod-package-'))
  const body = '#!/bin/sh\n# fixture'
  const hash = createHash('sha256').update(body).digest('hex')
  fs.writeFileSync(path.join(dir, name), body)
  fs.writeFileSync(path.join(dir, 'SHA256SUMS'), hash + '  ' + name + '\n')
})
afterEach(() => {
  vi.restoreAllMocks()
  fs.rmSync(dir, { recursive: true, force: true })
})

it('checks the open files and closes each handle after reading', () => {
  const stat = vi.spyOn(fs, 'fstatSync')
  const close = vi.spyOn(fs, 'closeSync')
  expect(packages(dir)).toHaveLength(1)
  expect(stat).toHaveBeenCalledTimes(2)
  for (const [fd] of stat.mock.calls) expect(close).toHaveBeenCalledWith(fd)
})

it('closes a rejected manifest and keeps a missing directory optional', () => {
  expect(packages(path.join(dir, 'missing'))).toEqual([])
  fs.truncateSync(path.join(dir, 'SHA256SUMS'), 4097)
  const stat = vi.spyOn(fs, 'fstatSync')
  const close = vi.spyOn(fs, 'closeSync')
  expect(() => packages(dir)).toThrow(/Invalid installer input/)
  expect(stat).toHaveBeenCalledOnce()
  expect(close).toHaveBeenCalledWith(stat.mock.calls[0][0])
})
