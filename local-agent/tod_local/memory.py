"""The API owns the evidence. RKS is a disposable per-request search index."""

import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4


def now():
    return datetime.now(timezone.utc).isoformat()


def search_private(records, term):
    """Private journal content never goes to the server."""
    return [
        r
        for r in records
        if term.casefold() in json.dumps(r, ensure_ascii=False).casefold()
    ]


class Journal:
    """Operator-only writes. A key rotation starts a new private journal."""

    def __init__(self, directory, origin, tenant, key):
        directory = Path(directory)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (
            directory.is_symlink()
            or directory.stat().st_mode & 0o077
            or directory.stat().st_uid != os.getuid()
        ):
            raise ValueError("Use a private journal directory")
        identity = hashlib.sha256(
            json.dumps([origin, tenant, key]).encode()
        ).hexdigest()
        self.path = directory / (identity + ".sqlite")
        self.db = sqlite3.connect(self.path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, at TEXT, device TEXT, kind TEXT, body TEXT)"
        )
        self.db.execute(
            "DELETE FROM records WHERE datetime(at) < datetime('now','-30 days')"
        )
        self.db.commit()

    def add(self, device, kind, text):
        if (
            kind not in ("note", "resolution", "topology")
            or not text.strip()
            or len(text) > (1000000 if kind == "topology" else 500)
        ):
            raise ValueError("Invalid entry")
        if re.search(
            r"(?i)password|passphrase|community|private.key|secret|token|bearer|mktp_|api.key|://[^/ ]+@",
            text,
        ):
            raise ValueError("Remove sensitive information")
        uid = str(uuid4())
        self.db.execute(
            "INSERT INTO records VALUES (?,?,?,?,?)",
            (uid, now(), str(UUID(device)), kind, text),
        )
        self.db.commit()
        return uid

    def delete(self, uid):
        with self.db:
            return self.db.execute(
                "DELETE FROM records WHERE id=?", (str(UUID(uid)),)
            ).rowcount

    def read(self, allowed, visible_devices=None):
        endpoints = None
        records = []
        for uid, at, device, kind, text in self.db.execute(
            "SELECT * FROM records ORDER BY at DESC"
        ):
            if device in allowed:
                if kind == "topology":
                    if endpoints is None:
                        endpoints = visible_devices() if visible_devices else allowed
                    links = json.loads(text)
                    visible = {
                        key: [item for item in links[key] if item in endpoints][:20]
                        for key in ("outgoing", "upstream")
                        if key in links
                    }
                    visible["omitted"] = sum(
                        len(links[k]) - len(v) for k, v in visible.items()
                    )
                    text = json.dumps(visible)
                records.append(
                    dict(
                        id=uid,
                        device_id=device,
                        at=at,
                        kind=kind,
                        text=text,
                        source="local:" + uid,
                    )
                )
                if len(records) == 200:
                    break
        return records


def incident_timeline(rows, hits):
    """Expand literal matches within one device's authorized snapshot."""

    def incident(row):
        if row["kind"] in ("alert", "recovered"):
            return row["id"]
        return row.get("facts", {}).get("incident_id")

    ids = {incident(r) for r in hits} - {None}
    linked = [r for r in rows if incident(r) in ids]
    anchors = [
        datetime.fromisoformat(r["at"])
        for r in linked
        if r["kind"] in ("alert", "recovered")
    ]

    def include(row):
        if incident(row) in ids or row in hits:
            return True
        if row["kind"] in (
            "config_change",
            "dependency_changed",
            "firmware",
            "note",
            "resolution",
            "topology",
        ):
            at = datetime.fromisoformat(row["at"])
            return any(abs((at - anchor).total_seconds()) <= 3600 for anchor in anchors)
        return False

    return sorted(
        filter(include, rows),
        key=lambda r: datetime.fromisoformat(r["at"]),
        reverse=True,
    )
