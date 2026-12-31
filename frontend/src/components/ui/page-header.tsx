import type { ReactNode } from 'react'

export function PageHeader({
  children,
  description,
  actions,
}: {
  children: ReactNode
  description?: string
  actions?: ReactNode
}) {
  return (
    <div className="page-heading">
      <h1>{children}</h1>
      {actions}
      {description && <p>{description}</p>}
    </div>
  )
}
