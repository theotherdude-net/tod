"""List UniFi site IDs locally, before assigning sites to TOD tenants."""

import argparse
import asyncio

from pydantic import ValidationError

from .sdk import IntegrationError
from .unifi import Console, list_sites


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True, help="HTTPS console origin")
    parser.add_argument("--key-file", required=True)
    parser.add_argument("--ca-file")
    parser.add_argument("--console-id")
    parser.add_argument("--key-label")
    args = parser.parse_args()
    try:
        console = Console.model_validate(vars(args))
        for site in asyncio.run(list_sites(console)):
            print(site.model_dump_json())
    except ValidationError:
        parser.error("Check the HTTPS console origin and file paths.")
    except IntegrationError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
