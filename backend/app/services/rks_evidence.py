"""RKS public JSON API v1. Each request owns a disposable, bounded index."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


MAX_TERMS = 20


def matches(items: list[dict], term: str) -> list[int]:
    return matches_all(items, [term])[term]


def matches_all(items: list[dict], terms: list[str]) -> dict[str, list[int]]:
    """Return the positions matching each term. One process indexes the rows once."""
    terms = list(dict.fromkeys(terms))
    if (
        len(items) > 200
        or not 1 <= len(terms) <= MAX_TERMS
        or not all(1 <= len(term) <= 80 and term.isprintable() for term in terms)
    ):
        raise ValueError("Invalid evidence window")
    bodies = [
        json.dumps(row, ensure_ascii=False, sort_keys=True, default=str).casefold() for row in items
    ]

    def command(method, **params):
        return json.dumps(dict(version=1, command=dict(method=method, params=params)))

    calls = [
        command(
            "table.create",
            name="evidence",
            fields=[dict(name="body", field_type="text", required=True)],
        )
    ]
    calls.extend(command("record.insert", table="evidence", data={"body": b}) for b in bodies)
    calls.extend(
        command("record.search", table="evidence", query=term.casefold(), limit=200, offset=0)
        for term in terms
    )
    # SQLite commits each API insert. Prefer private directories on RAM-backed Linux storage.
    ram = "/dev/shm"
    with TemporaryDirectory(dir=ram if os.access(ram, os.W_OK | os.X_OK) else None) as tmp:
        vault = Path(tmp) / "notes"
        vault.mkdir()
        proc = subprocess.run(
            [
                "/usr/local/bin/rks",
                "--db",
                str(Path(tmp) / "events.db"),
                "--vault",
                str(vault),
                "api",
            ],
            input="\n".join(calls) + "\n",
            text=True,
            cwd=tmp,
            env={},
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=8,
            check=True,
        )
    replies = [json.loads(line) for line in proc.stdout.splitlines()]
    if len(replies) != len(calls) or not all(
        r.get("version") == 1 and r.get("ok") is True for r in replies
    ):
        raise ValueError("Invalid RKS reply")
    found = {}
    for term, reply in zip(terms, replies[-len(terms) :]):
        hits = {r["data"]["body"] for r in reply["result"]}
        found[term] = [
            i for i, body in enumerate(bodies) if body in hits and term.casefold() in body
        ]
    return found
