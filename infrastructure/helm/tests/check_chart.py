"""Offline chart checks using synthetic values, Helm and PyYAML."""

import json
import subprocess
from pathlib import Path

import yaml

CHART = Path(__file__).resolve().parents[1]
ORIGIN = "https://tod.example.test"
EXTERNAL = {
    "enabled": False,
    "externalUrl": "postgresql+asyncpg://admin:synthetic@db/tod",
    "externalServiceUrl": "postgresql+asyncpg://tod_service:synthetic@db/tod",
    "externalAppUrl": "postgresql+asyncpg://app_user:synthetic@db/tod",
    "externalPollerUrl": "postgres://poller_user:synthetic@db/tod",
}


def render(values, error=None):
    api = values.get("api", {})
    values = {
        **values,
        # The chart has no default origin. Every render here supplies one.
        "api": {**api, "env": {"corsOrigins": ORIGIN, **api.get("env", {})}},
        "nats": {
            "apiPassword": "synthetic-api",
            "pollerPassword": "synthetic-poller",
            "externalPollerUrl": "nats://poller:synthetic@bus",
            **values.get("nats", {}),
        },
    }
    result = subprocess.run(
        ["helm", "template", "tod", str(CHART), "-f", "-"],
        input=yaml.safe_dump(values),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if error:
        assert result.returncode and error in result.stderr, result.stderr
        assert "synthetic" not in result.stderr
        return
    result.check_returncode()
    docs = {}
    for doc in yaml.safe_load_all(result.stdout):
        if not doc:
            continue
        if doc["kind"] != "Secret":
            assert "synthetic" not in str(doc)
        docs[doc["kind"], doc["metadata"]["name"]] = doc
    return docs


def refs(container):
    return {
        item["name"]: item["valueFrom"]["secretKeyRef"]
        for item in container["env"]
        if "secretKeyRef" in item.get("valueFrom", {})
    }


def check_collector():
    defaults = yaml.safe_load((CHART / "values.yaml").read_text())["collector"]
    assert "password" not in defaults
    off = render({})
    assert not any("collector" in name for _, name in off)
    assert "NATS_COLLECTOR_PASSWORD" not in off["Secret", "tod-secrets"]["stringData"]
    assert "collector.conf" not in off["ConfigMap", "tod-nats-config"]["data"]
    options = {
        "enabled": True,
        "password": "synthetic-collector",
        "bindAddress": "192.0.2.5",
        "sourceCIDRs": ["198.51.100.0/24"],
    }
    render({"collector": {k: v for k, v in options.items() if k != "password"}}, "collector.password")
    for field, invalid in (
        ("password", ""),
        ("password", "synthetic-api"),
        ("bindAddress", ""),
        ("bindAddress", "0.0.0.0"),
        ("sourceCIDRs", []),
        ("sourceCIDRs", ["0.0.0.0/0"]),
        ("grants", ["telemetry.events.main.*.*"]),
    ):
        render({"collector": dict(options, **{field: invalid})}, "collector." + field)
    grant = "telemetry.events.main.00000000-0000-4000-8000-000000000001.00000000-0000-4000-8000-000000000002"
    on = render({"collector": dict(options, grants=[grant])})
    pod = on["Deployment", "tod-collector"]["spec"]["template"]["spec"]
    assert not pod["automountServiceAccountToken"] and not pod.get("volumes")
    (c,) = pod["containers"]
    assert not c.get("envFrom") and not c.get("volumeMounts")
    assert set(refs(c)) == {"NATS_COLLECTOR_PASSWORD"}
    assert c["resources"]["limits"]["memory"] == "256Mi"
    assert c["args"] == ["collector"]
    sc = c["securityContext"]
    assert (
        sc["readOnlyRootFilesystem"]
        and sc["runAsNonRoot"]
        and not sc["allowPrivilegeEscalation"]
    )
    assert sc["capabilities"] == {"drop": ["ALL"]}
    svc = on["Service", "tod-collector"]["spec"]
    assert svc["externalTrafficPolicy"] == "Local" and svc["externalIPs"] == [
        "192.0.2.5"
    ]
    assert {(p["port"], p["targetPort"], p["protocol"]) for p in svc["ports"]} == {
        (514, 5514, "UDP"),
        (162, 5162, "UDP"),
        (2055, 2055, "UDP"),
        (6343, 6343, "UDP"),
    }
    policy = on["NetworkPolicy", "tod-collector"]["spec"]
    (egress,) = policy["egress"]
    assert egress["ports"] == [{"port": 4222, "protocol": "TCP"}]
    assert (
        egress["to"][0]["podSelector"]["matchLabels"]["app.kubernetes.io/component"]
        == "nats"
    )
    assert policy["ingress"][0]["from"] == [{"ipBlock": {"cidr": "198.51.100.0/24"}}]
    nats = on["StatefulSet", "tod-nats"]["spec"]["template"]["spec"]["containers"][0]
    assert nats["command"][
        -1
    ] == "/etc/nats/collector.conf" and "NATS_COLLECTOR_PASSWORD" in refs(nats)
    data = on["ConfigMap", "tod-nats-config"]["data"]
    assert grant in data[
        "collector-grants.conf"
    ] and "telemetry.events.main.*.*" not in str(data)
    assert "collector.conf" in data and "nats.conf" in data
    api = on["Deployment", "tod-api"]["spec"]["template"]["spec"]["containers"][0]
    assert {"name": "TOD_COLLECTOR", "value": "1"} in api["env"]
    print("Collector off, restricted UDP, broker and policy renders passed.")


def check_deny_list():
    unset = render({})
    assert "TOD_DEVICE_DENY_CIDRS" not in unset["ConfigMap", "tod"]["data"]
    docs = render({"deviceDenyCIDRs": ["192.0.2.0/24", "2001:db8::/32"]})
    assert (
        docs["ConfigMap", "tod"]["data"]["TOD_DEVICE_DENY_CIDRS"]
        == "192.0.2.0/24,2001:db8::/32"
    )
    for source in (unset, docs):
        for name in ("api", "poller"):
            pod = source["Deployment", f"tod-{name}"]["spec"]["template"]["spec"]
            (c,) = pod["containers"]
            assert {"configMapRef": {"name": "tod"}} in c["envFrom"]
            assert all(e["name"] != "TOD_DEVICE_DENY_CIDRS" for e in c["env"])
    for invalid in ("192.0.2.0/24", ["192.0.2.0/24", "pods"], ["192.0.2.0/24,198.51.100.0/24"], [""]):
        render({"deviceDenyCIDRs": invalid}, "deviceDenyCIDRs")
    print("Deny list unset by default, joined when supplied, malformed lists rejected.")


def check_site_networks():
    table = {"00000000-0000-4000-8000-000000000001": ["192.0.2.0/24", "2001:db8:1::/48"]}
    for values, expected in (({}, {}), ({"api": {"vpnSiteRoutes": table}}, table)):
        docs = render(values)
        assert json.loads(docs["ConfigMap", "tod"]["data"]["TOD_VPN_SITE_ROUTES"]) == expected
        for name in ("api", "poller"):
            pod = docs["Deployment", f"tod-{name}"]["spec"]["template"]["spec"]
            (c,) = pod["containers"]
            assert {"configMapRef": {"name": "tod"}} in c["envFrom"]
            assert all(e["name"] != "TOD_VPN_SITE_ROUTES" for e in c["env"])
    print("Site networks empty by default, and the API and the poller read the one value.")


def check_origins():
    for missing in ("", "  "):
        render({"api": {"env": {"corsOrigins": missing}}}, "api.env.corsOrigins must be set")
    for given in (ORIGIN, "https://tod.example.test,https://tod-lan.example.test"):
        docs = render({"api": {"env": {"corsOrigins": given}}})
        assert docs["ConfigMap", "tod"]["data"]["CORS_ORIGINS"] == given
    # The chart's own values carry no origin, so an install must supply one.
    shipped = yaml.safe_load((CHART / "values.yaml").read_text())
    assert shipped["api"]["env"]["corsOrigins"] == ""
    print("No default origin: a missing value is refused, a supplied one is passed through.")


def check():
    check_origins()
    check_deny_list()
    check_site_networks()
    check_collector()
    for enabled in (True, False):
        docs = render({"wireguard": {"enabled": enabled}})
        config = docs["ConfigMap", "tod"]["data"]
        assert (("Deployment", "tod-wireguard") in docs) == enabled
        for key in ("WIREGUARD_GATEWAY", "WIREGUARD_CONFIG_PATH"):
            assert (key in config) == enabled, key
        for name in ("api", "poller"):
            pod = docs["Deployment", f"tod-{name}"]["spec"]["template"]["spec"]
            containers = pod.get("initContainers", []) + pod["containers"]
            privileged = {
                c["name"]
                for c in containers
                if "NET_ADMIN" in c.get("securityContext", {}).get("capabilities", {}).get("add", [])
            }
            routing = "route-setup" if name == "api" else "poller"
            assert privileged == ({routing} if enabled else set())
            if not enabled:
                assert all(c["name"] != "route-setup" for c in containers)
                assert not any(
                    "wireguard" in m["name"]
                    for c in containers for m in c.get("volumeMounts", [])
                )

    bundled = render(
        {
            "secrets": {
                k: "synthetic@+ /%"
                for k in (
                    "dbPassword",
                    "dbAppPassword",
                    "dbServicePassword",
                    "dbPollerPassword",
                )
            },
            "redis": {"enabled": False, "externalUrl": "redis://:synthetic@cache/0"},
            "nats": {"enabled": False, "externalUrl": "nats://user:synthetic@bus"},
        }
    )
    external = render({"postgres": EXTERNAL})
    for docs in (bundled, external):
        config = docs["ConfigMap", "tod"]
        for key in ("TOD_VPN_SITE_ROUTES", "NOTIFICATION_DESTINATIONS"):
            assert json.loads(config["data"][key]) == {}
            assert key not in config["metadata"]
        paths = docs["Ingress", "tod"]["spec"]["rules"][0]["http"]["paths"]
        assert "/metrics" not in [p["path"] for p in paths]
        data = docs["Secret", "tod-secrets"]["stringData"]
        assert "BAO_UNSEAL_KEY" not in data and "OPENBAO_TOKEN" not in data
        api = docs["Deployment", "tod-api"]["spec"]["template"]["spec"]
        poller = docs["Deployment", "tod-poller"]["spec"]["template"]["spec"]
        api_env, poll_env = refs(api["containers"][0]), refs(poller["containers"][0])
        assert api_env["APP_USER_DATABASE_URL"]["key"] == "APP_USER_DATABASE_URL"
        assert api_env["DATABASE_URL"]["key"] == "DATABASE_URL"
        assert poll_env["DATABASE_URL"]["key"] == "POLLER_DATABASE_URL"
        assert "APP_USER_DATABASE_URL" not in poll_env
        assert api_env["OPENBAO_TOKEN"]["name"] == "tod-openbao-api"
        assert poll_env["OPENBAO_TOKEN"]["name"] == "tod-openbao-poller"
        migration = next(c for c in api["initContainers"] if c["name"] == "migrations")
        assert refs(migration)["DATABASE_URL"]["key"] == "MIGRATION_DATABASE_URL"
        assert refs(migration)["TOD_SERVICE_DATABASE_URL"]["key"] == "DATABASE_URL"
        assert "MIGRATION_DATABASE_URL" not in api_env
        wg = docs["Deployment", "tod-wireguard"]["spec"]["template"]["spec"]
        assert not wg["containers"][0]["securityContext"]["privileged"]
        assert not any("hostPath" in v for v in wg["volumes"])

    assert (
        "synthetic%40%2B%20%2F%25"
        in bundled["Secret", "tod-secrets"]["stringData"]["DATABASE_URL"]
    )
    postgres = bundled["StatefulSet", "tod-postgres"]["spec"]["template"]["spec"][
        "containers"
    ][0]
    for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
        assert postgres[probe]["exec"]["command"][:3] == [
            "pg_isready",
            "-h",
            "127.0.0.1",
        ]
    assert (
        postgres["startupProbe"]["periodSeconds"]
        * postgres["startupProbe"]["failureThreshold"]
        >= 240
    )
    data = external["Secret", "tod-secrets"]["stringData"]
    assert data["DATABASE_URL"] == EXTERNAL["externalServiceUrl"]
    assert data["MIGRATION_DATABASE_URL"] == EXTERNAL["externalUrl"]
    assert data["APP_USER_DATABASE_URL"] == EXTERNAL["externalAppUrl"]
    assert data["POLLER_DATABASE_URL"] == EXTERNAL["externalPollerUrl"]
    for key in (
        "externalAppUrl",
        "externalPollerUrl",
        "externalServiceUrl",
        "externalUrl",
    ):
        render({"postgres": {**EXTERNAL, key: ""}}, f"postgres.{key}")
    render(
        {"postgres": {**EXTERNAL, "externalAppUrl": EXTERNAL["externalUrl"]}},
        "distinct",
    )
    render(
        {"postgres": {**EXTERNAL, "externalPollerUrl": "postgres://admin@db/tod"}},
        "distinct",
    )
    render({"secrets": {"openbaoToken": "synthetic"}}, "Remove secrets.openbaoToken")
    render(
        {"openbao": {"apiTokenSecret": "same", "pollerTokenSecret": "same"}}, "distinct"
    )
    print("Bundled and external renders passed, invalid configurations rejected.")


if __name__ == "__main__":
    check()
