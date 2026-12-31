"""Run scripts/backup.sh against a stand-in docker.

The backup stops the key store for a consistent copy. These tests cover what
happens to it when the copy fails, the restart fails or the run is interrupted.
The stand-in keeps "is the key store running" as a file and cannot show what a
real Docker or OpenBao does.
"""

import json
import os
import shutil
import signal
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

DOCKER = r"""#!/usr/bin/env python3
import json, os, signal, sys, time
from pathlib import Path

state = Path(os.environ["FAKE_STATE"])
args = sys.argv[1:]
with (state / "log").open("a") as log:
    log.write(json.dumps(args) + "\n")
running = state / "openbao-running"
text = " ".join(args)

if args[0] == "inspect":
    if "State.Running" in text:
        print("true" if "postgres" in text or running.exists() else "false")
    elif "Mounts" in text:
        print("volume|tod_openbao_data|/var/lib/docker/volumes/tod_openbao_data/_data")
    else:
        print("tod-local/postgres:fixture")
elif args[0] == "stop":
    running.unlink()
elif args[0] == "start":
    if (state / "start-fails").exists():
        sys.exit("stand-in: the daemon refused to start the container")
    running.touch()
elif args[0] == "exec":
    if "wget" in text:
        if not running.exists():
            sys.exit(1)
        print('{"sealed":false}')
    elif "pg_dumpall" in text:
        print("CREATE ROLE postgres;")
    elif "pg_dump" in text:
        print("fixture dump")
    elif "extversion" in text:
        print("2.32.3")
elif args[0] == "run":
    if (state / "archive-fails").exists():
        sys.exit("stand-in: tar failed")
    if (state / "interrupt").exists():
        os.kill(os.getppid(), int((state / "interrupt").read_text()))
        time.sleep(0.2)
    out = next(a.split(":")[0] for a in args if a.endswith(":/out"))
    Path(out, "openbao-data.tar.gz").write_bytes(b"fixture keys")
"""


class Install:
    def __init__(self, tmp_path):
        self.project = tmp_path / "tod"
        self.state = tmp_path / "state"
        self.bin = tmp_path / "bin"
        self.tmp = tmp_path / "tmp"
        for folder in (self.project / "scripts", self.state, self.bin, self.tmp):
            folder.mkdir(parents=True)
        shutil.copy(ROOT / "scripts/backup.sh", self.project / "scripts/backup.sh")
        (self.project / ".env.prod").write_text("BAO_UNSEAL_KEY=fixture\n")
        docker = self.bin / "docker"
        docker.write_text(DOCKER)
        docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
        self.running = self.state / "openbao-running"
        self.running.touch()

    def backup(self):
        return subprocess.run(
            ["bash", "scripts/backup.sh"],
            cwd=self.project,
            env={
                "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                "HOME": str(self.tmp),
                "TMPDIR": str(self.tmp),
                "FAKE_STATE": str(self.state),
            },
            capture_output=True,
            text=True,
            timeout=60,
        )

    def calls(self, verb):
        lines = (self.state / "log").read_text().splitlines()
        return [argv for argv in map(json.loads, lines) if argv[0] == verb]


@pytest.fixture
def install(tmp_path):
    return Install(tmp_path)


def test_a_backup_stops_the_key_store_once_and_starts_it_again(install):
    result = install.backup()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OpenBao is unsealed again" in result.stdout
    assert len(install.calls("stop")) == len(install.calls("start")) == 1
    assert install.running.exists()
    assert len(list((install.project / "backups").glob("tod-backup-*.tar.gz"))) == 1


def test_a_failed_copy_starts_the_key_store_again(install):
    (install.state / "archive-fails").touch()
    result = install.backup()
    assert result.returncode == 1
    assert "Failed to archive OpenBao storage" in result.stderr
    assert install.running.exists()
    assert "STOPPED" not in result.stderr
    assert not list((install.project / "backups").glob("*.tar.gz"))


def test_a_failed_copy_and_a_failed_restart_say_the_key_store_is_stopped(install):
    (install.state / "archive-fails").touch()
    (install.state / "start-fails").touch()
    result = install.backup()
    assert result.returncode == 1
    assert "Failed to archive OpenBao storage" in result.stderr
    assert "tod_openbao is STOPPED" in result.stderr
    assert "docker start tod_openbao" in result.stderr
    assert "the daemon refused to start the container" in result.stderr


def test_a_failed_restart_after_a_good_copy_says_the_key_store_is_stopped(install):
    (install.state / "start-fails").touch()
    result = install.backup()
    assert result.returncode != 0
    assert "tod_openbao is STOPPED" in result.stderr
    assert "docker start tod_openbao" in result.stderr
    assert not list((install.project / "backups").glob("*.tar.gz"))


@pytest.mark.parametrize("sent", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_an_interrupted_backup_starts_the_key_store_again(install, sent):
    (install.state / "interrupt").write_text(str(int(sent)))
    result = install.backup()
    assert result.returncode not in (0, 1), result.stdout + result.stderr
    assert install.calls("stop"), "the run was interrupted before the key store stopped"
    assert install.running.exists()
    assert "started again" in result.stderr
    assert not list((install.project / "backups").glob("*.tar.gz"))
