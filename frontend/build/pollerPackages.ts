import { createHash } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { pollerPlatforms, type PollerPlatform } from '../src/lib/pollerPlatforms'

function read(file: string, limit: number) {
  const info = fs.lstatSync(file)
  if (!info.isFile() || info.size === 0 || info.size > limit)
    throw new Error('Invalid installer input: ' + path.basename(file))
  return fs.readFileSync(file)
}

// The directory is optional. Never fetch a missing binary or copy arbitrary
// files from the operator's working directory into the public frontend.
export function packages(dir: string) {
  if (!fs.existsSync(dir)) return []
  const files = new Set(fs.readdirSync(dir))
  const available = (Object.keys(pollerPlatforms) as PollerPlatform[]).filter((id) =>
    files.has(pollerPlatforms[id].file),
  )
  if (!available.length) return []
  const manifest = read(path.join(dir, 'SHA256SUMS'), 4096).toString('utf8')
  const lines = manifest.trimEnd().split(/\r?\n/)
  return available.map((platform) => {
    const name = pollerPlatforms[platform].file
    const bytes = read(path.join(dir, name), 64 * 1024 * 1024)
    const sha256 = createHash('sha256').update(bytes).digest('hex')
    const entries = lines.filter((line) => line.endsWith('  ' + name))
    if (entries.length !== 1 || entries[0] !== sha256 + '  ' + name)
      throw new Error('Installer checksum mismatch: ' + name)
    const ext = path.extname(name)
    const magic = ext === '.run' ? '#!/bin/sh\n' : 'MZ'
    if (!bytes.subarray(0, magic.length).equals(Buffer.from(magic)))
      throw new Error('Unexpected installer format: ' + name)
    return { platform, sha256, bytes, file: 'assets/pollers/' + sha256 + ext }
  })
}
