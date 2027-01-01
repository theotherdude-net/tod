import { createHash } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { pollerPlatforms, type PollerPlatform } from '../src/lib/pollerPlatforms'

function read(file: string, limit: number) {
  const { O_RDONLY, O_NOFOLLOW, O_NONBLOCK } = fs.constants
  const fd = fs.openSync(file, O_RDONLY | (O_NOFOLLOW ?? 0) | (O_NONBLOCK ?? 0))
  try {
    const info = fs.fstatSync(fd)
    const invalid = () => new Error('Invalid installer input: ' + path.basename(file))
    if (!info.isFile() || info.size === 0 || info.size > limit) throw invalid()
    // On platforms without O_NOFOLLOW, verify the name refers to this open file.
    if (!O_NOFOLLOW) {
      const named = fs.lstatSync(file)
      if (!named.isFile() || named.dev !== info.dev || named.ino !== info.ino) throw invalid()
    }
    // One extra byte detects growth without letting a changing file exceed the budget.
    const bytes = Buffer.alloc(info.size + 1)
    let used = 0
    while (used < bytes.length) {
      const count = fs.readSync(fd, bytes, used, bytes.length - used, null)
      if (!count) break
      used += count
    }
    if (used !== info.size) throw invalid()
    return bytes.subarray(0, used)
  } finally {
    fs.closeSync(fd)
  }
}

// The directory is optional. Never fetch a missing binary or copy arbitrary
// files from the operator's working directory into the public frontend.
export function packages(dir: string) {
  let files: Set<string>
  try {
    files = new Set(fs.readdirSync(dir))
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return []
    throw error
  }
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
