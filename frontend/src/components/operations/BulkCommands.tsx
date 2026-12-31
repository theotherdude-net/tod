import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { deviceGroupsApi } from '@/lib/api'
import { checkCommandBlocked } from '@/lib/commandPolicy'
import { getErrorMessage } from '@/lib/errors'
import { routerTargets } from '@/lib/routerTargets'
import { useFleetSelection } from '@/hooks/useFleetSelection'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { PrepareRun, RecentRuns, RunReport } from './BulkRun'
import { RouterChoice } from './RouterChoice'

/** One command, the routers to run it on, and the review that comes before anything is sent. */
export function BulkCommands({ tenantId }: { tenantId: string }) {
  const [command, setCommand] = useState('')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [run, setRun] = useState('')
  const devices = useQuery({
    queryKey: ['router-targets', tenantId],
    queryFn: ({ signal }) => routerTargets(tenantId, signal),
    retry: false,
  })
  const groups = useQuery({
    queryKey: ['device-groups', tenantId],
    queryFn: () => deviceGroupsApi.list(tenantId),
  })
  const inventory = useFleetSelection(tenantId)
  const brought = devices.data?.filter(d => inventory.ids.has(d.id)) ?? []
  const blocked = command.trim() ? checkCommandBlocked(command) : null

  if (run) {
    return (
      <>
        <Button variant="secondary" className="mb-4" onClick={() => setRun('')}>Back to commands</Button>
        <RunReport key={run} tenant={tenantId} id={run} />
      </>
    )
  }

  return (
    <>
      <div className="rounded-lg border border-border bg-panel p-6">
        <Label htmlFor="bulk-command">Command</Label>
        <Input id="bulk-command" className="mt-2 font-mono" placeholder="/system/resource/print" autoComplete="off" spellCheck={false}
          value={command} onChange={e => setCommand(e.target.value)} />
        {blocked && <p role="alert" className="mt-2 text-sm text-error">{blocked}</p>}

        <h2 className="mb-3 mt-8 font-semibold">Run it on</h2>
        {brought.length > 0 && (
          <Button variant="secondary" size="sm" className="mb-3" onClick={() => setSelected(new Set(brought.map(d => d.id)))}>
            Use the {brought.length} you selected in Devices
          </Button>
        )}
        {devices.isError ? (
          <p role="alert" className="text-sm">
            {getErrorMessage(devices.error, 'The device list did not load.')}{' '}
            <Button size="sm" variant="secondary" onClick={() => void devices.refetch()}>Try again</Button>
          </p>
        ) : devices.data ? (
          devices.data.length
            ? <RouterChoice devices={devices.data} groups={groups.data} selected={selected} onChange={setSelected} />
            : <p className="text-sm text-text-secondary">This organization has no RouterOS devices.</p>
        ) : <p role="status" className="text-sm text-text-secondary">Loading devices…</p>}

        <div className="mt-6">
          <PrepareRun tenant={tenantId} plan={{ command }} ids={devices.data?.filter(d => selected.has(d.id)).map(d => d.id) ?? []}
            disabled={!command.trim() || !!blocked || devices.isError} onReady={setRun} />
        </div>
      </div>
      <RecentRuns tenant={tenantId} kind="command" onOpen={setRun} />
    </>
  )
}
