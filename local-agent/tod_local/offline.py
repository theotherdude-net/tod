"""Operator-selected local MLX interpreter and weights. No profile or network access via prompts."""

import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
from contextlib import contextmanager, ExitStack


@contextmanager
def worker(python, directory):
    if sys.platform != "darwin" or not Path(directory).is_dir():
        raise ValueError("Use an existing Mac model directory")
    script = Path(__file__).with_name("mlx_worker.py")
    cmd = [
        "/usr/bin/sandbox-exec",
        "-p",
        "(version 1)(allow default)(deny network*)",
        str(Path(python).absolute()),
        "-I",
        str(script),
        str(Path(directory).resolve(strict=True)),
        "--choice",
    ]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={
            "HOME": os.environ["HOME"],
            "PATH": "/usr/bin:/bin",
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
        },
    ) as proc:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)

                def generate(prompt):
                    proc.stdin.write((json.dumps(prompt) + "\n").encode())
                    proc.stdin.flush()
                    if not selector.select(60):
                        raise TimeoutError
                    line = os.read(proc.stdout.fileno(), 2048)
                    if not line:
                        raise EOFError
                    record = json.loads(line)
                    if not isinstance(record, dict) or not isinstance(
                        record.get("answer"), str
                    ):
                        raise ValueError("Invalid MLX response")
                    return record

                yield generate
        finally:
            proc.kill()


def local_diagnosis(client, device, python, directory, alert=None):
    """Start inference only after evidence validation. Reuse weights for one retry."""
    from .assessment import diagnose

    with ExitStack() as stack:
        generate = None

        def choose(prompt):
            nonlocal generate
            if generate is None:
                generate = stack.enter_context(worker(python, directory))
            return generate(prompt)["answer"]

        if alert:
            from .incident import review

            return review(client, alert, choose, device)
        return diagnose(client, device, choose)
