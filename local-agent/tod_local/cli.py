"""Local commands. Model clients can only call the read-only tools in server.py."""

import argparse
import json
import os
from pathlib import Path
import sys
from .client import Client, private


def options():
    parser = argparse.ArgumentParser(prog="tod")
    sub = parser.add_subparsers(required=True, dest="command")
    agent = sub.add_parser("agent").add_subparsers(required=True, dest="action")
    setup = agent.add_parser("setup")
    for arg in ("origin", "tenant", "key-file", "ca-file"):
        setup.add_argument("--" + arg, required=arg != "ca-file")
    serve = agent.add_parser("serve")
    msp = agent.add_parser("msp")
    record = agent.add_parser("record")
    record.add_argument("device")
    record.add_argument(
        "--resolution", action="store_true", help="Mark an operator-verified resolution"
    )
    delete = agent.add_parser("forget")
    delete.add_argument("id")
    capture = agent.add_parser("capture")
    diagnosis = sub.add_parser("diagnose")
    diagnosis.add_argument("device")
    diagnosis.add_argument(
        "--alert", help="Review the opening of this device alert by UUID"
    )
    diagnosis.add_argument("--config", type=Path, required=True)
    diagnosis.add_argument("--mlx-python", type=Path)
    diagnosis.add_argument("--model-dir", type=Path)
    ctx = sub.add_parser("context")
    for cmd in (setup, serve, msp, record, delete, capture, ctx):
        cmd.add_argument("--config", type=Path, required=True)
    ctx.add_argument(
        "kind",
        choices=[
            "inventory",
            "topology",
            "alerts",
            "history",
            "memory",
            "incident",
            "resolutions",
        ],
    )
    ctx.add_argument("--device")
    ctx.add_argument("--term")
    ctx.add_argument("--page", type=int, default=1)
    ctx.add_argument("--limit", type=int, default=20)
    ctx.add_argument("--markdown", action="store_true")
    return parser.parse_args()


def run(a):
    path = a.config.absolute()
    if getattr(a, "action", None) == "setup":
        config = dict(
            origin=a.origin,
            tenant=a.tenant,
            key_file=str(Path(a.key_file).absolute()),
            state=str(path.parent / "journals"),
        )
        if a.ca_file:
            config["ca_file"] = str(Path(a.ca_file).resolve(strict=True))
        c = Client(config)
        c.history(limit=1)
        c.query("inventory", limit=1)
        c.query("memory", term="firmware", limit=1)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("x") as out:
            json.dump(config, out)
        print(
            json.dumps(
                {
                    "mcpServers": {
                        "tod": {
                            "command": "tod",
                            "args": ["agent", "serve", "--config", str(path)],
                        }
                    }
                },
                indent=2,
            )
        )
        return
    if a.command == "agent" and a.action == "msp":
        from .msp import server

        server(path).run(transport="stdio")
        return
    if a.command == "agent" and a.action == "serve":
        from .server import server

        server(path).run(transport="stdio")
        return
    c = Client(json.loads(private(path)))
    if a.command == "diagnose":
        from .assessment import diagnose
        from .incident import review
        from .offline import local_diagnosis

        if bool(a.model_dir) != bool(a.mlx_python):
            raise ValueError("Specify both local MLX options")
        if a.model_dir:
            result = local_diagnosis(c, a.device, a.mlx_python, a.model_dir, a.alert)
        elif a.alert:
            result = review(c, a.alert, device=a.device)
        else:
            result = diagnose(c, a.device)
        print(json.dumps(result))
        return
    if a.command == "context":
        result = c.query(a.kind, a.page, a.limit, a.device, a.term)
        if a.markdown:
            print(
                "# TOD", a.kind, "\n\n", result["observed_at"], "\n", result["source"]
            )
            for row in result["items"]:
                print("- ", json.dumps(row).replace("<", "&lt;").replace(">", "&gt;"))
            for gap in result["gaps"]:
                print("\n", gap)
            if result["more"]:
                print("\nMore records available on the next page.")
        else:
            print(json.dumps(result))
        return
    journal = c.journal()
    try:
        if a.action == "forget":
            print("Removed", journal.delete(a.id))
            return
        c.history(limit=1)
        if a.action == "capture":
            graph = c.get("topology")
            links = {
                node["id"]: {"outgoing": [], "upstream": []} for node in graph["nodes"]
            }
            for edge in graph["edges"]:
                source, target = edge["source"], edge["target"]
                if source in links and target in links:
                    links[source]["outgoing"].append(target)
                    if edge.get("directed") is True:
                        links[target]["upstream"].append(source)
            for device, groups in links.items():
                body = json.dumps({k: sorted(v) for k, v in groups.items()})
                previous = journal.db.execute(
                    "SELECT body FROM records WHERE device=? AND kind='topology' ORDER BY at DESC LIMIT 1",
                    (device,),
                ).fetchone()
                if not previous or previous[0] != body:
                    print(journal.add(device, "topology", body))
        else:
            (device,) = c.allowed(a.device)
            print(
                "Enter one sanitized line without credentials or raw configuration.",
                file=sys.stderr,
            )
            print(
                journal.add(device, "resolution" if a.resolution else "note", input())
            )
    finally:
        journal.db.close()


def main():
    os.umask(0o077)
    try:
        run(options())
    except Exception as e:
        print(
            "TOD request failed. Check the profile, permissions and connection.",
            type(e).__name__,
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
