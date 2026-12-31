// The single-file build runs inside a module worker under TOD's existing script policy.
declare module 'sql.js/dist/sql-asm-memory-growth.js' {
  type Cell = number | string | Uint8Array | null
  interface Statement {
    step(): boolean
    get(): Cell[]
    free(): void
  }
  export default function initSqlJs(): Promise<{
    Database: new (db: Uint8Array) => {
      run(statement: string): void
      exec(statement: string): { values: Cell[][] }[]
      prepare(statement: string): Statement
      close(): void
    }
  }>
}
