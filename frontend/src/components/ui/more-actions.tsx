import { Ellipsis } from 'lucide-react'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from './dropdown-menu'

export function MoreActions({
  label,
  action,
  onSelect,
  disabled,
}: {
  label: string
  action: string
  onSelect: () => void
  disabled?: boolean
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        aria-label={`More actions for ${label}`}
        className="inline-grid size-8 place-items-center rounded hover:bg-elevated"
      >
        <Ellipsis size={16} />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" onClick={(e) => e.stopPropagation()}>
        <DropdownMenuItem disabled={disabled} className="text-error" onSelect={onSelect}>
          {action}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
