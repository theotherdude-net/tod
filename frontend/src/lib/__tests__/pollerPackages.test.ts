import { expect, it } from 'vitest'
import { mkdtempSync, rmSync, writeFileSync, symlinkSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { packages } from '../../../build/pollerPackages'

it('only emits local checked installers with fixed names', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'tod-bundle-'))
  try {
    expect(packages(dir)).toEqual([])
    const write = (file: string, data: string) => writeFileSync(path.join(dir, file), data)
    const name = 'TOD-Agent-V10-linux-x64.run'
    const body = '#!/bin/sh\n# TOD ARCHIVE\nfixture'
    const hash = createHash('sha256').update(body).digest('hex')
    write(name, body)
    write('extra.txt', 'private marker')
    expect(() => packages(dir)).toThrow(/SHA256SUMS/)
    write('SHA256SUMS', hash + '  ' + name + '\n')
    const list = packages(dir)
    expect(list).toHaveLength(1)
    expect(list[0]).toMatchObject({ platform: 'linux-x64', sha256: hash })
    expect(list[0].file).toMatch(/^assets\/pollers\/[a-f0-9]+\.run$/)
    write(name, 'changed')
    expect(() => packages(dir)).toThrow(/checksum/i)
    write(name, body)
    write('SHA256SUMS', hash + '  ../' + name + '\n')
    expect(() => packages(dir)).toThrow()
    write('SHA256SUMS', hash + '  ' + name + '\n' + hash + '  ' + name + '\n')
    expect(() => packages(dir)).toThrow()
    write('SHA256SUMS', hash + '  ' + name + '\n')
    symlinkSync(name, path.join(dir, 'TOD-Agent-V10-linux-arm64.run'))
    expect(() => packages(dir)).toThrow()
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
