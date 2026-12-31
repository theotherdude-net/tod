import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { fleetRefresh } from "./fleetRefresh";

afterEach(() => vi.useRealTimers());

it("batches 1,000 routine polls and leaves unrelated devices, tenants and peak rankings alone", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const refresh = fleetRefresh(client, "a");
  const keys = [
    ["device", "a", "1"],
    ["device", "a", "other"],
    ["workspace", "a"],
    ["devices", "a"],
    ["fleet-devices", "a"],
    ["fleet-summary", "a"],
    ["workspace", "b"],
  ];
  keys.forEach((k) => client.setQueryData(k, {}));
  const stale = () => keys.map((k) => client.getQueryState(k)?.isInvalidated);
  for (let i = 0; i < 1000; i++)
    refresh.enqueue({ tenant_id: "a", device_id: String(i), status: "online" });
  refresh.enqueue({ tenant_id: "b", device_id: "other", status: "offline" });
  await vi.advanceTimersByTimeAsync(9999);
  expect(stale().some(Boolean)).toBe(false);
  await vi.advanceTimersByTimeAsync(1);
  expect(stale()).toEqual([true, false, true, true, true, false, false]);
  client.clear();
});

it("prioritizes offline and recovery, coalesces repeats, and cancels on tenant changes", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const calls = vi.spyOn(client, "invalidateQueries");
  const refresh = fleetRefresh(client, "a");
  const send = (status: string) => refresh.enqueue({ device_id: "d", status });
  send("online");
  send("offline");
  await vi.advanceTimersByTimeAsync(1000);
  expect(calls).toHaveBeenCalledTimes(1);
  send("offline");
  await vi.advanceTimersByTimeAsync(1000);
  expect(calls).toHaveBeenCalledTimes(1);
  send("online");
  await vi.advanceTimersByTimeAsync(1000);
  expect(calls).toHaveBeenCalledTimes(2);
  send("offline");
  refresh.cancel();
  await vi.advanceTimersByTimeAsync(12000);
  expect(calls).toHaveBeenCalledTimes(2);
});

it("keeps a trailing recovery while a slow request runs and cancels pending work on unmount", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  let release!: () => void;
  const calls = vi.spyOn(client, "invalidateQueries").mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        release = resolve;
      }),
  );
  const refresh = fleetRefresh(client, "a");
  refresh.enqueue({ device_id: "a1", status: "offline" });
  await vi.advanceTimersByTimeAsync(1000);
  refresh.enqueue({ device_id: "a1", status: "online" });
  await vi.advanceTimersByTimeAsync(15000);
  expect(calls).toHaveBeenCalledTimes(1);
  release();
  await vi.advanceTimersByTimeAsync(1001);
  expect(calls).toHaveBeenCalledTimes(2);
  refresh.cancel();
});
