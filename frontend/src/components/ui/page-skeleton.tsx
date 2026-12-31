function Placeholder({ count, grid = false }: { count: number; grid?: boolean }) {
  return <div role="status" aria-label="Loading" className={grid ? 'grid gap-4 md:grid-cols-2 lg:grid-cols-3' : 'space-y-3'}>
    {Array.from({ length: count }, (_, i) =>
      <div key={i} className={'rounded bg-elevated motion-safe:animate-pulse ' + (grid ? 'h-36' : 'h-9')} />
    )}
  </div>
}

export function TableSkeleton() { return <Placeholder count={6} /> }
export function CardGridSkeleton() { return <Placeholder count={6} grid /> }
export function DetailPageSkeleton() { return <Placeholder count={3} /> }
