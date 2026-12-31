"""Exercise the release gate offline without pushing an image or using a token."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
VERSION = (ROOT / "VERSION").read_text().strip()
FLOW = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
VERIFY = FLOW["jobs"]["verify"]
PUBLISH = FLOW["jobs"]["publish"]
STEPS = VERIFY["steps"]
SERVICES = ["api", "poller", "frontend", "winbox-worker", "terminal"]


def step(name):
    return next(s["run"] for s in STEPS if s.get("name") == name)


def shell(script, **env):
    return subprocess.run(
        ["bash", "-c", script], env={**os.environ, **env}, cwd=ROOT, text=True, capture_output=True
    )


def test_release_separates_publication_and_verifies_inputs():
    assert FLOW["permissions"] == {}
    assert VERIFY["permissions"] == {"contents": "read"}
    assert PUBLISH["permissions"] == {"packages": "write"}
    assert PUBLISH["needs"] == "verify"
    assert PUBLISH["if"] == (
        "github.event_name == 'push' && github.ref_type == 'tag' && "
        "github.event.repository.visibility == 'public'"
    )
    for item in STEPS + PUBLISH["steps"]:
        if "uses" in item:
            assert re.search(r"@[0-9a-f]{40}$", item["uses"])
        if "run" in item:
            subprocess.run(["bash", "-n"], input=item["run"], text=True, check=True)
    assert all("continue-on-error" not in s and "if" not in s for s in STEPS)
    scripts = "\n".join(s.get("run", "") for s in STEPS)
    assert "docker push" not in scripts and "docker login" not in scripts
    assert (
        scripts.index("trivy image") < scripts.index("smoke_test.sh") < scripts.index("docker save")
    )
    assert scripts.index("-t tod-frontend:release .") < scripts.index(
        "tod-frontend:release nginx -t"
    )
    assert FLOW["env"]["SERVICES"].split() == SERVICES
    assert all(f"-t tod-{service}:release " in scripts for service in SERVICES)
    publish = "\n".join(s.get("run", "") for s in PUBLISH["steps"])
    assert "docker build" not in publish
    assert (
        publish.index("sha256sum --check")
        < publish.index("docker load")
        < publish.index("docker push")
    )


def workflow(name):
    path = ROOT / ".github/workflows" / f"{name}.yml"
    return yaml.load(path.read_text(), Loader=yaml.BaseLoader)


def test_website_build_cannot_publish_on_push():
    site = workflow("pages")
    assert site["permissions"] == {"contents": "read"}
    assert site["on"]["push"]["branches"] == ["main"]
    option = site["on"]["workflow_dispatch"]["inputs"]["deploy"]
    assert option["type"] == "boolean" and option["default"] == "false"
    build = site["jobs"]["build"]
    assert "permissions" not in build
    assert not any("pages@" in s.get("uses", "") for s in build["steps"])
    commands = "\n".join(s.get("run", "") for s in build["steps"])
    assert 'scripts/build_website.py --output "$RUNNER_TEMP/tod-v10" --offline' in commands
    assert "findability.cjs" in commands and "phone" in commands
    upload = next(s for s in build["steps"] if "upload-artifact@" in s.get("uses", ""))
    assert upload["with"]["path"] == "${{ runner.temp }}/tod-v10"
    assert upload["with"]["if-no-files-found"] == "error"
    deploy = site["jobs"]["deploy"]
    assert deploy["needs"] == "build"
    assert deploy["if"] == (
        "github.event_name == 'workflow_dispatch' && inputs.deploy && "
        "github.event.repository.visibility == 'public' && github.ref == 'refs/heads/main'"
    )
    assert deploy["permissions"] == {"contents": "read", "pages": "write", "id-token": "write"}
    assert any("download-artifact@" in s.get("uses", "") for s in deploy["steps"])
    assert not any("checkout@" in s.get("uses", "") for s in deploy["steps"])


def test_ci_packages_only_the_tested_revision_and_installers():
    ci = workflow("ci")
    assert ci["permissions"] == {"contents": "read"}
    jobs = ci["jobs"]
    assert {"terminal", "installers", "companion"} <= set(jobs["build"]["needs"])
    assert jobs["terminal"]["uses"] == "./.github/workflows/terminal.yml"
    assert jobs["source"]["needs"] == "build"
    commands = "\n".join(s.get("run", "") for s in jobs["source"]["steps"])
    assert "git archive" in commands and '"$GITHUB_SHA"' in commands
    assert "sha256sum" in commands
    for flow, build in ((ci, "build"), (workflow("release"), "verify")):
        assert flow["jobs"]["installers"]["uses"] == "./.github/workflows/installers.yml"
        steps = flow["jobs"][build]["steps"]
        inputs = next(s["with"] for s in steps if "download-artifact@" in s.get("uses", ""))
        assert inputs["artifact-ids"] == "${{ needs.installers.outputs.bundle_id }}"
        assert inputs["path"] == "frontend/agent-installers"
    installers = workflow("installers")
    assert set(installers["on"]) == {"workflow_call"}
    assert installers["permissions"] == {"contents": "read"}
    matrix = installers["jobs"]["linux"]["strategy"]["matrix"]["include"]
    assert {e["target"] for e in matrix} == {
        "x86_64-unknown-linux-musl",
        "aarch64-unknown-linux-musl",
    }
    assert set(installers["jobs"]["bundle"]["needs"]) == {"linux", "windows"}


def test_staging_uses_pinned_actions_and_read_only_checkouts():
    for name in ("ci", "terminal", "pages", "installers"):
        flow = workflow(name)
        for job in flow["jobs"].values():
            for step in job.get("steps", []):
                action = step.get("uses")
                if action:
                    assert re.search(r"@[a-f0-9]{40}$", action)
                    if action.startswith("actions/checkout@"):
                        assert step["with"]["persist-credentials"] == "false"
                assert "continue-on-error" not in step
                if "run" in step and step.get("shell", "bash") == "bash":
                    subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
                assert "docker push" not in step.get("run", "")


def test_backend_ci_provisions_jetstream_before_running_tests():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    steps = workflow("ci")["jobs"]["backend-test"]["steps"]
    commands = "\n".join(step.get("run", "") for step in steps)
    broker = services["nats"]["image"]
    assert f"{broker} -js" in commands
    assert "127.0.0.1:4222:4222" in commands
    assert (
        commands.index(broker)
        < commands.index(".jetstream().account_info()")
        < commands.index("python -m app.migrate")
        < commands.index("python -m pytest tests/ -x")
    )


def test_ci_leaves_table_and_sequence_permissions_to_the_migrations():
    steps = workflow("ci")["jobs"]["backend-test"]["steps"]
    commands = "\n".join(step.get("run", "") for step in steps)
    before_migrations = commands.split("python -m app.migrate", 1)[0].upper()
    assert "CREATE ROLE APP_USER" in before_migrations
    assert "GRANT USAGE ON SCHEMA PUBLIC TO APP_USER" in before_migrations
    assert "ALTER DEFAULT PRIVILEGES" not in before_migrations
    assert "GRANT ALL" not in before_migrations


def test_backend_ci_isolates_cluster_wide_roles_and_collector_streams():
    steps = workflow("ci")["jobs"]["backend-test"]["steps"]
    scripts = [step.get("run", "") for step in steps]
    setup = next((s for s in scripts if "TOD_EMPTY_TEST_DB=" in s), "")
    assert "TEST_COLLECTOR_NATS_URL=" in setup
    assert "TOD_EMPTY_TEST_DB=postgresql+asyncpg://" in setup
    assert "TEST_COLLECTOR_NATS_URL=nats://" in setup
    assert "$GITHUB_ENV" in setup
    # The disposable cluster and collector must never share the main test
    # database or broker. Reuse the checked images without exposing host ports.
    image = "docker inspect -f '{{.Image}}'"
    address = "docker inspect -f '{{.NetworkSettings.Networks.bridge.IPAddress}}'"
    for name, original in [("ci-empty", "ci-postgres"), ("ci-collector", "ci-nats")]:
        assert f"--name {name}" in setup
        assert f"{image} {original}" in setup
        assert f"{address} {name}" in setup
    assert "-js" in setup and "pg_isready" in setup
    assert " -p " not in setup and "--publish" not in setup
    readiness = next(
        i for i, script in enumerate(scripts) if ".jetstream().account_info()" in script
    )
    assert "TEST_COLLECTOR_NATS_URL" in scripts[readiness]
    assert (
        scripts.index(setup)
        < readiness
        < next(i for i, s in enumerate(scripts) if "python -m pytest tests/ -x" in s)
    )


def test_ci_exercises_deployment_database_and_openbao_versions():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    chart = yaml.safe_load((ROOT / "infrastructure/helm/values.yaml").read_text())
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    for name in ("postgres", "openbao", "redis", "wireguard"):
        image = chart[name]["image"]
        assert services[name]["image"] == f"{image['repository']}:{image['tag']}"
        assert services[name]["image"] == f"tod-local/{name}:{VERSION}"
        recipe = ROOT / "infrastructure/dependencies" / services[name]["build"]["dockerfile"]
        for line in recipe.read_text().splitlines():
            if line.startswith("FROM "):
                assert re.search(r"@sha256:[0-9a-f]{64}$", line.split()[1])
    assert services["nats-ready"]["image"] == services["redis"]["image"]
    for job in (VERIFY, ci["build"], ci["backend-test"]):
        steps = "\n".join(item.get("run", "") for item in job["steps"])
        assert "infrastructure/dependencies/Dockerfile.$service" in steps
        assert f"tod-local/$service:{VERSION}" in steps


def test_release_tag_must_match_version(tmp_path):
    version = (ROOT / "RELEASE").read_text().strip()
    output = tmp_path / "output"
    for tag in ["vlatest", "v1/other", "v0.0.0-mismatch", f"v{version}-rc1", f"v{version}\nx=y"]:
        result = shell(
            step("Validate release tag"),
            GITHUB_EVENT_NAME="push",
            GITHUB_REF_NAME=tag,
            GITHUB_OUTPUT=str(output),
        )
        assert result.returncode and not output.exists()
    result = shell(
        step("Validate release tag"),
        GITHUB_EVENT_NAME="push",
        GITHUB_REF_NAME="v" + version,
        GITHUB_OUTPUT=str(output),
    )
    assert result.returncode == 0, result.stderr
    tags = version if "-rc." in version else f"{version} latest"
    assert output.read_text() == f"tags={tags}\n"


DEPENDENCIES = ["postgres", "redis", "openbao", "prometheus", "wireguard", "mailpit"]
IMAGES = [f"tod-{s}:release" for s in SERVICES] + [f"tod-local/{s}:{VERSION}" for s in DEPENDENCIES]


def test_release_scans_all_local_compose_dependencies():
    dependencies = set()
    for filename in ("docker-compose.yml", "docker-compose.observability.yml"):
        services = yaml.safe_load((ROOT / filename).read_text())["services"]
        for name, service in services.items():
            if service.get("build", {}).get("context") == "./infrastructure/dependencies":
                assert service["image"] == f"tod-local/{name}:{VERSION}"
                assert (
                    ROOT / service["build"]["context"] / service["build"]["dockerfile"]
                ).is_file()
                dependencies.add(name)
    assert dependencies == set(DEPENDENCIES)


@pytest.mark.parametrize("failure", [None, *IMAGES])
def test_release_collects_every_scan_and_blocks_any_failure(failure):
    result = shell(
        'trivy() { echo "$*"; [[ "${!#}" != "$FAIL_IMAGE" ]]; }\n' + step("Scan all local images"),
        SERVICES=FLOW["env"]["SERVICES"],
        FAIL_IMAGE=failure or "",
    )
    assert result.returncode == int(failure is not None)
    assert result.stdout.splitlines() == [
        "image --image-src docker --scanners vuln,secret --severity HIGH,CRITICAL "
        f"--exit-code 1 {name}"
        for name in IMAGES
    ]


@pytest.mark.parametrize("tags", [(VERSION, "latest"), (f"{VERSION}-rc.1",)])
def test_publish_targets_version_before_latest(tags):
    script = PUBLISH["steps"][-1]["run"]
    result = shell(
        'docker() { case "$1" in login) cat >/dev/null ;; push) echo "$2" ;; esac; }\n' + script,
        **FLOW["env"],
        TAGS=" ".join(tags),
        GHCR_TOKEN="fixture",
        GITHUB_ACTOR="fixture",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        f"{FLOW['env']['IMAGE_PREFIX']}/{name}:{tag}" for tag in tags for name in SERVICES
    ]
