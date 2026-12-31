import type { QueryClient } from "@tanstack/react-query";

type Status = { device_id: string; status: string; tenant_id?: string };

// Routine polls update the fleet in batches. Failures and recoveries get
// the next one-second batch even when a routine refresh was scheduled.
export function fleetRefresh(client: QueryClient, tenant: string | null) {
  const pending = new Set<string>();
  const offline = new Set<string>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let urgent = false;
  let refreshing = false;

  function schedule() {
    if (timer === undefined && !refreshing && pending.size)
      timer = setTimeout(flush, urgent ? 1000 : 10000);
  }

  async function flush() {
    timer = undefined;
    refreshing = true;
    const ids = new Set(pending);
    pending.clear();
    urgent = false;
    try {
      await client.invalidateQueries({
        predicate: ({ queryKey: [key, org, id] }) => {
          if (org !== tenant) return false;
          if (key === "device") return ids.has(String(id));
          return (
            key === "workspace" || key === "devices" || key === "fleet-devices"
          );
        },
      });
    } finally {
      refreshing = false;
      schedule();
    }
  }

  return {
    enqueue({ tenant_id, device_id, status }: Status) {
      if (!tenant || !device_id || (tenant_id && tenant_id !== tenant)) return;
      const down = status === "offline";
      if (down !== offline.has(device_id)) {
        if (down) offline.add(device_id);
        else offline.delete(device_id);
        if (!urgent) {
          urgent = true;
          clearTimeout(timer);
          timer = undefined;
        }
      }
      pending.add(device_id);
      schedule();
    },
    cancel() {
      clearTimeout(timer);
      timer = undefined;
      urgent = false;
      pending.clear();
      offline.clear();
    },
  };
}
