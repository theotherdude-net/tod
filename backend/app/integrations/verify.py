"""Check a single UniFi site read-only. Print aggregate counts, never identifiers."""

import argparse
import asyncio
import json
from uuid import uuid4

from .observations import client_counts, collect
from .unifi import Binding, IntegrationError, UniFi, list_sites


async def verify(binding):
    if not any(site.id == binding.site_id for site in await list_sites(binding)):
        raise IntegrationError("Site unavailable.")
    adapter = UniFi(binding)
    rows = await collect(adapter)
    devices = [rows[s] for s in rows["inventory"]["ids"]]
    samples = [d["sample"] for d in devices if d["sample"] is not None]
    clients = await client_counts(adapter)
    return dict(
        adopted=len(devices),
        online=sum(d["status"] == "online" for d in devices),
        offline=sum(d["status"] == "offline" for d in devices),
        statistics=len(samples),
        traffic=sum(s.get("rx_bps") is not None and s.get("tx_bps") is not None for s in samples),
        uplinks=sum(bool(d["parent"]) for d in devices),
        partial=rows["health"]["partial"],
        clients=clients["total"],
        wireless=clients["wireless"],
        wired=clients["wired"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--key-file", required=True)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--ca-file")
    parser.add_argument("--console-id")
    parser.add_argument("--key-label")
    try:
        binding = Binding(
            **vars(parser.parse_args()), tenant_id=uuid4(), id=uuid4(), label="Validation"
        )
        print(json.dumps(asyncio.run(verify(binding))))
    except ValueError:
        parser.error("Check the origin, UUID and file paths.")
    except IntegrationError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
