import initSqlJs from 'sql.js/dist/sql-asm-memory-growth.js'
import { archiveLimit, archiveSizeError, unsupported, type ImportMode } from './dudeFormat'
import { project } from './dudeObjects'

function reject(): never {
  throw new Error(unsupported)
}

async function inflate(file: File) {
  if (file.size > archiveLimit) throw new Error(archiveSizeError)
  const reader = file.stream().pipeThrough(new DecompressionStream('gzip')).getReader()
  let length = 0
  const chunks: Uint8Array[] = []
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    length += value.byteLength
    if (length > archiveLimit) {
      await reader.cancel()
      throw new Error(archiveSizeError)
    }
    chunks.push(value)
  }
  const data = new Uint8Array(length)
  let offset = 0
  for (const chunk of chunks) {
    data.set(chunk, offset)
    offset += chunk.byteLength
  }
  return data
}

// Read regular root entries only. No filesystem extraction, path resolution or tar extensions.
export function extractSnapshot(tar: Uint8Array) {
  const decoder = new TextDecoder()
  let snapshot: Uint8Array | undefined
  let offset = 0
  let count = 0
  while (offset + 512 <= tar.length) {
    const header = tar.subarray(offset, offset + 512)
    if (!header.some(Boolean)) {
      if (!snapshot || tar.length - offset < 1024 || tar.subarray(offset).some(Boolean)) reject()
      return snapshot
    }
    if (++count > 4096) reject()
    const field = (start: number, width: number) =>
      decoder.decode(header.subarray(start, start + width)).split('\0')[0]
    const octal = (start: number, width: number) => {
      const value = field(start, width).trim()
      if (!/^[0-7]+$/.test(value)) reject()
      return parseInt(value, 8)
    }
    const sum = header.reduce((acc, b, i) => acc + (i >= 148 && i < 156 ? 32 : b), 0)
    if (sum !== octal(148, 8)) reject()
    const length = octal(124, 12)
    const type = header[156]
    const name = field(0, 100)
    offset += 512
    if (offset + length > tar.length || ![0, 48, 53].includes(type)) reject()
    if (!field(345, 155)) {
      if (name === 'dude.db-wal' || name === 'dude.db-journal') reject()
      if (name === 'dude.db') {
        if (snapshot || type === 53 || !length) reject()
        snapshot = tar.subarray(offset, offset + length)
      }
    }
    offset += Math.ceil(length / 512) * 512
  }
  return reject()
}

export async function readSnapshot(data: Uint8Array, tenant: string, mode: ImportMode) {
  if (
    data.length < 100 ||
    data.length > archiveLimit ||
    new TextDecoder().decode(data.subarray(0, 16)) !== 'SQLite format 3\0' ||
    data[18] !== data[19] ||
    ![1, 2].includes(data[18])
  )
    reject()
  // Only the worker's private copy is changed. A standalone snapshot needs rollback mode.
  data[18] = data[19] = 1
  const SQL = await initSqlJs()
  const db = new SQL.Database(data)
  try {
    db.run(
      'PRAGMA trusted_schema=OFF; PRAGMA query_only=ON; PRAGMA temp_store=MEMORY; PRAGMA cell_size_check=ON',
    )
    if (db.exec('PRAGMA user_version')[0]?.values[0][0] !== 2) reject()
    if (
      !db.exec(
        "SELECT 1 FROM pragma_table_list WHERE schema='main' AND name='objs' AND type='table'",
      ).length
    )
      reject()
    // Reject views and generated fields. Only the two stored columns are needed.
    if (
      db.exec(
        "SELECT count(*) FROM pragma_table_xinfo('objs') WHERE name IN ('id','obj') AND hidden=0",
      )[0]?.values[0][0] !== 2
    )
      reject()
    const statement = db.prepare(
      "SELECT id, CASE WHEN typeof(obj)='blob' AND length(obj)<=1048576 THEN obj END FROM main.objs NOT INDEXED LIMIT 50001",
    )
    function* rows(): Generator<[number, Uint8Array]> {
      while (statement.step()) {
        const [id, blob] = statement.get()
        if (typeof id !== 'number' || !(blob instanceof Uint8Array)) reject()
        yield [id, blob]
      }
    }
    try {
      return project(rows(), tenant, mode)
    } finally {
      statement.free()
    }
  } finally {
    db.close()
  }
}

export async function readExport(file: File, tenant: string, mode: ImportMode) {
  return readSnapshot(extractSnapshot(await inflate(file)), tenant, mode)
}
