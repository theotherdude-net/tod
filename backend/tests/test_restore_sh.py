"""Run scripts/restore.sh against a stand-in docker and a temporary install directory.

The stand-in records every call and keeps volumes, containers and the list of
running containers as files. It answers the way Docker Compose answered in a
same-host rollback rehearsal: no project loads without its environment file.
It cannot show what a real Docker, PostgreSQL or OpenBao does.
"""

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VARIABLE = "TOD_OPENBAO_DATA_VOLUME"
ARCHIVED_ENV = "POSTGRES_DB=tod\nBAO_UNSEAL_KEY=archived-fixture\n"
OLD_VOLUME = "tod_openbao_data"
NEIGHBOUR_VOLUME = "neighbour_openbao_data"
NAMES_NEIGHBOUR = ARCHIVED_ENV + f"{VARIABLE}={NEIGHBOUR_VOLUME}\n"
OVERRIDE = "--replace-other-project-volume"
STACK = ["tod_api", "tod_poller", "tod_postgres", "tod_openbao"]

DOCKER = r"""#!/usr/bin/env python3
import json, os, shutil, sys
from pathlib import Path

state = Path(os.environ["FAKE_STATE"])
project = Path(os.environ["FAKE_PROJECT"])
args = sys.argv[1:]
with (state / "log").open("a") as log:
    log.write(json.dumps({"argv": args, "variable": os.environ.get("TOD_OPENBAO_DATA_VOLUME")}) + "\n")


def lines(name):
    path = state / name
    return path.read_text().split() if path.exists() else []


def env_file_value(path, key):
    for line in Path(path).read_text().splitlines():
        if line.startswith(key + "="):
            value = line.split("=", 1)[1]
    return locals().get("value", "")


def compose(args):
    env_file = ".env"
    while args and args[0].startswith("-"):
        if args[0] == "--env-file":
            env_file = args[1]
        args = args[2:]
    command, rest = args[0], args[1:]
    # The shipped production file also names .env.prod on the API service.
    for needed in dict.fromkeys([env_file, ".env.prod"]):
        if not Path(needed).is_file():
            sys.exit(f"couldn't find env file: {Path(needed).resolve()}")
    volume = (
        os.environ.get("TOD_OPENBAO_DATA_VOLUME")
        or env_file_value(env_file, "TOD_OPENBAO_DATA_VOLUME")
        or "tod_openbao_data"
    )
    if command == "config":
        if (state / "config-fails").exists():
            sys.exit("stand-in: compose could not load the project")
        print(json.dumps({
            "name": "tod",
            "services": {
                "postgres": {
                    "image": "tod-local/postgres:fixture",
                    "volumes": [{
                        "type": "bind",
                        "source": str(project / "docker-data/postgres"),
                        "target": "/var/lib/postgresql/data",
                    }],
                },
                "openbao": {
                    "image": "tod-local/openbao:fixture",
                    "volumes": [{"type": "volume", "source": "openbao_data", "target": "/openbao/data"}],
                },
            },
            "volumes": {"openbao_data": {"name": volume}},
        }))
    elif command == "down":
        if (state / "down-fails").exists():
            sys.exit("stand-in: the daemon refused to stop the containers")
        (state / "running").write_text("")
        (state / "containers").unlink(missing_ok=True)
    elif command in ("create", "up"):
        if not (state / "volumes" / volume).exists():
            (state / "volume-projects").mkdir(exist_ok=True)
            (state / "volume-projects" / volume).write_text("tod")
        (state / "volumes" / volume).mkdir(parents=True, exist_ok=True)
        (state / "containers").write_text(volume)
        if command == "up":
            (state / "running").write_text("tod_api tod_poller tod_postgres tod_openbao")
    elif command == "start":
        (state / "running").write_text(" ".join(lines("running") + rest))


def inspect(args):
    name = [a for a in args if not a.startswith("-") and "{{" not in a][0]
    template = [a for a in args if "{{" in a][0]
    if "State.Running" in template:
        if name not in lines("running") and not (state / "containers").exists():
            sys.exit(1)
        print("true" if name in lines("running") else "false")
        return
    if not (state / "containers").exists():
        sys.exit(f"Error: No such object: {name}")
    volume = (state / "containers").read_text()
    if "com.docker.compose.project" in template:
        print("tod")
    elif "Mounts" in template:
        print(f"volume|{volume}|/var/lib/docker/volumes/{volume}/_data")
    else:
        print("tod-local/postgres:fixture")


def mounted(source):
    return Path(source) if source.startswith("/") else state / "volumes" / source


def run(args):
    script = args[-1]
    mounts = {}
    for index, arg in enumerate(args):
        if arg == "-v":
            parts = args[index + 1].split(":")
            mounts[parts[1]] = parts[0]
    if "/dst" in mounts:
        # Docker creates a missing volume or bind source when it mounts it.
        mounted(mounts["/dst"]).mkdir(parents=True, exist_ok=True)
    if "ls -A /dst" in script:
        sys.exit(1 if any(mounted(mounts["/dst"]).iterdir()) else 0)
    if "PG_VERSION" in script:
        data = mounted(mounts["/dst"]) if "/dst" in mounts else project / "docker-data/postgres"
        sys.exit(1 if (data / "PG_VERSION").exists() else 0)
    if "cp -a /in/." in script:
        if "-exec rm -rf" in script:
            shutil.rmtree(mounted(mounts["/dst"]))
        shutil.copytree(mounts["/in"], mounted(mounts["/dst"]), dirs_exist_ok=True)


def execute(args):
    text = " ".join(args)
    if "wget" in text:
        print('{"sealed":false}')
    elif "pg_available_extensions" in text:
        print("2.32.3")
    elif "pg_roles" in text:
        print("CREATE ROLE postgres;")
    elif "to_regclass" in text:
        print("t")
    elif "count(*) FROM devices" in text:
        print("3")
    elif "count(*) FROM config_backup_runs" in text:
        print("0")
    elif "license_key" in text:
        print("none")
    elif "-i" in args:
        sys.stdin.read()


if args[0] == "compose":
    compose(args[1:])
elif args[0] == "inspect":
    inspect(args[1:])
elif args[0] == "ps":
    wanted = [a.split("=", 1)[1] for a in args if a.startswith("volume=")]
    if not wanted:
        print("\n".join(lines("running")))
    else:
        # Containers that have this volume mounted and are running.
        others = state / "mounted-by" / wanted[0]
        if others.exists():
            print(others.read_text())
        mine = state / "containers"
        if "tod_openbao" in lines("running") and mine.exists() and mine.read_text() == wanted[0]:
            print("tod_openbao (project tod)")
elif args[:2] == ["volume", "inspect"]:
    if not (state / "volumes" / args[2]).is_dir():
        sys.exit(1)
    if "com.docker.compose.project" in " ".join(args):
        owner = state / "volume-projects" / args[2]
        print(owner.read_text() if owner.exists() else "")
elif args[:2] == ["image", "inspect"]:
    sys.exit(1 if (state / "no-image").exists() else 0)
elif args[0] == "run":
    run(args[1:])
elif args[0] == "exec":
    execute(args[1:])
"""


def _tar(entries):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, data in entries:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return raw.getvalue()


class Install:
    """A temporary install directory, the stand-in's state and one archive."""

    def __init__(self, tmp_path, archived_env=ARCHIVED_ENV):
        self.project = tmp_path / "tod"
        self.state = tmp_path / "state"
        self.bin = tmp_path / "bin"
        self.tmp = tmp_path / "tmp"
        for folder in (self.project / "scripts", self.state / "volumes", self.bin, self.tmp):
            folder.mkdir(parents=True)
        for name in ("scripts/restore.sh", "scripts/check_backup_archive.py", "setup.py"):
            shutil.copy(ROOT / name, self.project / name)
        docker = self.bin / "docker"
        docker.write_text(DOCKER)
        docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
        payload = {
            "globals.sql": b"CREATE ROLE postgres;\nCREATE ROLE tod_service;\n",
            "env": archived_env.encode(),
            "database.dump": b"fixture",
            "git-store.absent": b"",
            "openbao-data.tar.gz": _tar([("./raft/raft.db", b"archived keys")]),
        }
        manifest = "".join(
            f"  {hashlib.sha256(data).hexdigest()}  ./{name}\n" for name, data in payload.items()
        )
        payload["MANIFEST"] = ("contents:\n" + manifest).encode()
        self.archive = tmp_path / "tod-backup-20261214-010203.tar.gz"
        self.archive.write_bytes(
            _tar([(f"tod-backup-20261214-010203/{name}", data) for name, data in payload.items()])
        )
        self.env_file = self.project / ".env.prod"

    def environment(self, **extra):
        return {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.tmp),
            "TMPDIR": str(self.tmp),
            "FAKE_STATE": str(self.state),
            "FAKE_PROJECT": str(self.project),
            **extra,
        }

    def restore(self, *options, **extra):
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        return subprocess.run(
            ["bash", "scripts/restore.sh", "--sha256", digest, str(self.archive), *options],
            cwd=self.project,
            env=self.environment(**extra),
            capture_output=True,
            text=True,
            timeout=60,
        )

    def upgraded(self, running=()):
        """The same host after an upgrade: every store the archive replaces is in use."""
        self.env_file.write_text("BAO_UNSEAL_KEY=upgraded-fixture\n")
        database = self.project / "docker-data/postgres"
        database.mkdir(parents=True)
        (database / "PG_VERSION").write_text("17\n")
        self.volume(OLD_VOLUME).mkdir()
        (self.volume(OLD_VOLUME) / "raft.db").write_text("upgraded keys")
        self.created_by(OLD_VOLUME, "tod")
        (self.state / "containers").write_text(OLD_VOLUME)
        (self.state / "running").write_text(" ".join(running))

    def volume(self, name):
        return self.state / "volumes" / name

    def created_by(self, volume, project):
        (self.state / "volume-projects").mkdir(exist_ok=True)
        (self.state / "volume-projects" / volume).write_text(project)

    def neighbour(self, running):
        """Another installation on this host, whose key store the archive names."""
        self.volume(NEIGHBOUR_VOLUME).mkdir()
        (self.volume(NEIGHBOUR_VOLUME) / "raft.db").write_text("the neighbour's keys")
        self.created_by(NEIGHBOUR_VOLUME, "neighbour")
        if running:
            (self.state / "mounted-by").mkdir()
            (self.state / "mounted-by" / NEIGHBOUR_VOLUME).write_text(
                "neighbour_openbao (project neighbour)"
            )

    def calls(self):
        log = self.state / "log"
        return (
            [json.loads(line)["argv"] for line in log.read_text().splitlines()]
            if log.exists()
            else []
        )

    def compose_commands(self):
        return [
            next(word for word in argv[1:] if word in ("config", "down", "create", "start", "up"))
            for argv in self.calls()
            if argv[0] == "compose"
        ]

    def snapshot(self):
        """Every file and directory in the install directory and the stand-in, bar its log."""
        found = {}
        for base in (self.project, self.state):
            for path in sorted(base.rglob("*")):
                if path != self.state / "log":
                    found[str(path)] = path.read_bytes() if path.is_file() else None
        return found


@pytest.fixture
def install(tmp_path):
    return Install(tmp_path)


def _start_command(output):
    return next(line.strip() for line in output.splitlines() if line.strip().endswith(" up -d"))


def test_a_fresh_directory_restores_into_the_default_volume(install):
    result = install.restore()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Restore complete" in result.stdout
    assert install.env_file.read_text() == ARCHIVED_ENV
    assert (install.volume(OLD_VOLUME) / "raft/raft.db").read_text() == "archived keys"
    assert _start_command(result.stdout) == (
        "docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.prod up -d"
    )
    order = install.compose_commands()
    assert order[-3:] == ["create", "start", "start"]


def test_force_replaces_a_stopped_install_in_place(install):
    install.upgraded()
    result = install.restore("--force")
    assert result.returncode == 0, result.stdout + result.stderr
    assert install.env_file.read_text() == ARCHIVED_ENV
    assert (install.volume(OLD_VOLUME) / "raft/raft.db").read_text() == "archived keys"
    assert not (install.volume(OLD_VOLUME) / "raft.db").exists()


def test_a_stack_that_cannot_be_stopped_is_not_called_down(install):
    install.upgraded(running=STACK)
    (install.state / "down-fails").write_text("")
    before = install.snapshot()
    result = install.restore("--force")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Stack is down" not in result.stdout
    for name in STACK:
        assert name in result.stderr
    assert "the daemon refused to stop the containers" in result.stderr
    assert install.snapshot() == before
    assert install.compose_commands()[-1] == "down"
    assert not set(install.compose_commands()) & {"create", "start"}


def test_running_containers_are_refused_when_compose_cannot_load_the_project(install):
    """Seen in the rehearsal: the environment file was moved aside first."""
    install.upgraded(running=STACK)
    install.env_file.rename(install.project / ".env.prod.upgraded")
    before = install.snapshot()
    result = install.restore(**{VARIABLE: "tod_openbao_restored"})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Stack is down" not in result.stdout
    for name in STACK:
        assert name in result.stderr
    assert (
        "docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.prod down"
        in (result.stderr)
    )
    assert "Put the environment file back first" in result.stderr
    assert "while the environment file is still in place" not in result.stderr
    assert install.snapshot() == before
    assert not set(install.compose_commands()) & {"down", "create", "start"}


def test_the_printed_start_command_mounts_the_volume_that_was_restored(install):
    install.upgraded()
    install.env_file.rename(install.project / ".env.prod.upgraded")
    (install.project / "docker-data/postgres").rename(
        install.project / "docker-data/postgres.upgraded"
    )
    result = install.restore(**{VARIABLE: "tod_openbao_restored"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert (install.volume("tod_openbao_restored") / "raft/raft.db").read_text() == "archived keys"
    assert (install.volume(OLD_VOLUME) / "raft.db").read_text() == "upgraded keys"
    assert "Recorded TOD_OPENBAO_DATA_VOLUME=tod_openbao_restored in .env.prod" in result.stdout
    assert "only difference from the environment file in the archive" in result.stdout

    # A new shell: the variable that selected the volume is gone.
    started = subprocess.run(
        _start_command(result.stdout),
        shell=True,
        cwd=install.project,
        env=install.environment(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert started.returncode == 0, started.stderr
    assert (install.state / "containers").read_text() == "tod_openbao_restored"
    assert install.env_file.read_text() == ARCHIVED_ENV + f"{VARIABLE}=tod_openbao_restored\n"


def test_the_selected_volume_replaces_the_one_the_archive_names(tmp_path):
    install = Install(tmp_path, ARCHIVED_ENV + f"{VARIABLE}={OLD_VOLUME}\nPOSTGRES_USER=postgres\n")
    install.volume(OLD_VOLUME).mkdir()
    (install.volume(OLD_VOLUME) / "raft.db").write_text("upgraded keys")
    result = install.restore(**{VARIABLE: "tod_openbao_restored"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert install.env_file.read_text() == (
        ARCHIVED_ENV + f"POSTGRES_USER=postgres\n{VARIABLE}=tod_openbao_restored\n"
    )
    assert stat.S_IMODE(install.env_file.stat().st_mode) == 0o600


def test_every_refusal_is_reported_at_once_and_nothing_is_changed(install):
    install.upgraded(running=STACK)
    before = install.snapshot()
    result = install.restore()
    assert result.returncode == 1, result.stdout + result.stderr
    said = result.stderr
    assert "Nothing was changed" in said
    assert "tod_api tod_openbao tod_poller tod_postgres" in said
    assert "while the environment file is still in place" in said
    assert "sudo" not in said
    assert ".env.prod already exists" in said
    assert f"volume {OLD_VOLUME}" in said and f"{VARIABLE}=" in said
    database = install.project / "docker-data/postgres"
    assert f"mv {database} {database}.before-restore" in said
    order = [
        said.index(text) for text in ("are running", ".env.prod already", "key store", "database")
    ]
    assert order == sorted(order)
    assert install.snapshot() == before
    assert not set(install.compose_commands()) & {"down", "create", "start"}


def test_a_refusal_after_the_environment_file_was_moved_leaves_nothing_behind(install):
    install.upgraded()
    install.env_file.rename(install.project / ".env.prod.upgraded")
    before = install.snapshot()
    result = install.restore()
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"volume {OLD_VOLUME}" in result.stderr
    assert "docker-data/postgres" in result.stderr
    assert ".env.prod already exists" not in result.stderr
    assert install.snapshot() == before
    assert not install.env_file.exists()
    assert not set(install.compose_commands()) & {"down", "create", "start"}


def test_doing_what_the_refusal_says_makes_the_second_run_succeed(install):
    install.upgraded()
    first = install.restore()
    assert first.returncode == 1
    database = install.project / "docker-data/postgres"
    install.env_file.rename(install.project / ".env.prod.before-restore")
    database.rename(f"{database}.before-restore")
    second = install.restore(**{VARIABLE: "tod_openbao_restored"})
    assert second.returncode == 0, second.stdout + second.stderr
    assert (install.volume("tod_openbao_restored") / "raft/raft.db").read_text() == "archived keys"


def test_an_existing_volume_is_not_guessed_at_without_the_image(install):
    install.volume(OLD_VOLUME).mkdir()
    (install.state / "no-image").write_text("")
    before = install.snapshot()
    result = install.restore()
    assert result.returncode == 1, result.stdout + result.stderr
    assert "tod-local/postgres:fixture" in result.stderr
    assert install.snapshot() == before


def test_it_says_whose_script_and_whose_release_files_before_changing_anything(install):
    """A return to the previous version runs this script beside older release files."""
    install.upgraded(running=STACK)
    (install.project / "VERSION").write_text("9.16.0\n")
    before = install.snapshot()
    result = install.restore()
    assert result.returncode == 1
    script_version = (ROOT / "VERSION").read_text().strip()
    said = f"This is the restore script of TOD {script_version}. "
    said += f"The release files in {install.project} are TOD 9.16.0."
    assert said in result.stdout
    assert result.stdout.index(said) < result.stdout.index("== Unpacking archive")
    assert install.snapshot() == before


def test_release_files_without_a_version_are_called_unknown(install):
    result = install.restore()
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"The release files in {install.project} are TOD of an unknown version" in result.stdout
    assert "No such file" not in result.stderr


@pytest.mark.parametrize("options", [("--force",), ("--force", OVERRIDE)])
def test_force_never_empties_a_key_store_a_running_container_has_mounted(tmp_path, options):
    install = Install(tmp_path, NAMES_NEIGHBOUR)
    install.neighbour(running=True)
    before = install.snapshot()
    result = install.restore(*options)
    assert result.returncode == 1, result.stdout + result.stderr
    said = result.stderr
    assert f"The key store volume {NEIGHBOUR_VOLUME} is in use" in said
    assert "neighbour_openbao (project neighbour)" in said
    assert "Stop that installation first" in said
    assert "No option overrides this" in said
    assert install.snapshot() == before
    assert not set(install.compose_commands()) & {"create", "start"}


def test_force_refuses_a_key_store_another_project_created(tmp_path):
    install = Install(tmp_path, NAMES_NEIGHBOUR)
    install.neighbour(running=False)
    before = install.snapshot()
    result = install.restore("--force")
    assert result.returncode == 1, result.stdout + result.stderr
    said = result.stderr
    assert (
        f"The key store volume {NEIGHBOUR_VOLUME} was created by the Compose project neighbour"
        in said
    )
    assert "This installation is the project tod." in said
    assert f"{VARIABLE}=" in said and OVERRIDE in said
    assert install.snapshot() == before
    assert not set(install.compose_commands()) & {"create", "start"}


def test_the_named_option_lets_force_replace_a_stopped_project_s_key_store(tmp_path):
    install = Install(tmp_path, NAMES_NEIGHBOUR)
    install.neighbour(running=False)
    result = install.restore("--force", OVERRIDE)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (install.volume(NEIGHBOUR_VOLUME) / "raft/raft.db").read_text() == "archived keys"
    assert not (install.volume(NEIGHBOUR_VOLUME) / "raft.db").exists()


def test_the_named_option_means_nothing_without_force(install):
    result = install.restore(OVERRIDE)
    assert result.returncode == 1
    assert f"{OVERRIDE} only has a meaning together with --force" in result.stderr
    assert install.calls() == []


def test_force_reads_the_archive_s_volume_before_replacing_the_old_environment_file(tmp_path):
    """In place, the file being replaced names this installation's volume, the archive another."""
    install = Install(tmp_path, NAMES_NEIGHBOUR)
    install.upgraded()
    install.neighbour(running=True)
    before = install.snapshot()
    result = install.restore("--force")
    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        f"The key store volume {NEIGHBOUR_VOLUME} is in use. Nothing was changed." in result.stderr
    )
    assert install.env_file.read_text() == "BAO_UNSEAL_KEY=upgraded-fixture\n"
    assert install.snapshot() == before
    assert not set(install.compose_commands()) & {"down", "create", "start"}


def test_force_refuses_when_the_old_environment_file_names_a_neighbour_s_volume(install):
    """The other way round: the file being replaced names it, the archive does not."""
    install.upgraded()
    install.neighbour(running=True)
    install.env_file.write_text(f"BAO_UNSEAL_KEY=upgraded-fixture\n{VARIABLE}={NEIGHBOUR_VOLUME}\n")
    before = install.snapshot()
    result = install.restore("--force")
    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        f"The key store volume {NEIGHBOUR_VOLUME} is in use. Nothing was changed." in result.stderr
    )
    assert install.snapshot() == before
    assert not set(install.compose_commands()) & {"down", "create", "start"}


def test_the_volume_chosen_for_the_run_is_the_one_force_checks(tmp_path):
    """A name given for this run wins over both files, so their volumes are not the target."""
    install = Install(tmp_path, NAMES_NEIGHBOUR)
    install.neighbour(running=True)
    result = install.restore("--force", **{VARIABLE: "tod_openbao_restored"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert (install.volume(NEIGHBOUR_VOLUME) / "raft.db").read_text() == "the neighbour's keys"
    assert (install.volume("tod_openbao_restored") / "raft/raft.db").read_text() == "archived keys"


def test_force_checks_the_created_container_when_compose_could_not_say_beforehand(tmp_path):
    install = Install(tmp_path, NAMES_NEIGHBOUR)
    install.upgraded()
    install.neighbour(running=True)
    (install.state / "config-fails").touch()
    result = install.restore("--force")
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"The key store volume {NEIGHBOUR_VOLUME} is in use" in result.stderr
    assert "The environment file was already replaced" in result.stderr
    assert (install.volume(NEIGHBOUR_VOLUME) / "raft.db").read_text() == "the neighbour's keys"
    assert "start" not in install.compose_commands()


def test_force_on_a_clean_directory_restores_as_before(install):
    result = install.restore("--force")
    assert result.returncode == 0, result.stdout + result.stderr
    assert install.env_file.read_text() == ARCHIVED_ENV
    assert (install.volume(OLD_VOLUME) / "raft/raft.db").read_text() == "archived keys"
    assert install.compose_commands()[-3:] == ["create", "start", "start"]


def test_force_replaces_a_volume_nobody_labelled(install):
    """A volume made with docker volume create carries no project."""
    install.volume(OLD_VOLUME).mkdir()
    (install.volume(OLD_VOLUME) / "raft.db").write_text("old keys")
    result = install.restore("--force")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (install.volume(OLD_VOLUME) / "raft.db").exists()
