"""Who can reach a self-hosted TCKDB, and through which port.

Pinned here:

* only the web UI and Caddy publish a port off loopback. Every other
  service's published port names 127.0.0.1 literally, so no setting can move
  it, and no service but cloudflared shares the host's network;
* rendered by ``docker compose config`` with the web UI on every interface
  and every profile on, the database, the object store and the API port are
  still on 127.0.0.1;
* ``tckdb_make_env.sh --access`` sets the bind, the profiles, the URL, the
  mode, the cookies and the proxy header together, and compose run from the
  files it writes starts the services and ports that access implies;
* the Caddyfile replaces X-Real-IP and has a snippet for every tls choice the
  compose file can name, and caddy refuses to start without a domain;
* the frontend image believes X-Real-IP only from its own networks.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
COMPOSE = yaml.safe_load(COMPOSE_FILE.read_text())
SERVICES = COMPOSE["services"]
MAKE_ENV = REPO_ROOT / "backend/scripts/ops/tckdb_make_env.sh"
CADDYFILE = REPO_ROOT / "deploy/caddy/Caddyfile"
FRONTEND = REPO_ROOT / "frontend"
REAL_IP_SCRIPT = FRONTEND / "scripts/ops/real_ip_from.sh"

WEB_PORT = "${TCKDB_WEB_BIND:-127.0.0.1}:${TCKDB_WEB_PORT:-8011}:8080"
CADDY_PORTS = [
    "${TCKDB_HTTP_PORT:-80}:80",
    "${TCKDB_HTTPS_PORT:-443}:443",
    "${TCKDB_HTTPS_PORT:-443}:443/udp",
]
ALL_PROFILES = "selfhost,caddy,cloudflare,worker,mcp"
SECRETS = "DB_PASSWORD=x\nDB_ADMIN_PASSWORD=x\nS3_SECRET_KEY=x\n"


# ---------------------------------------------------------------------------
# Published ports, as written
# ---------------------------------------------------------------------------


def test_only_the_web_ui_and_caddy_publish_off_loopback() -> None:
    published = {name: svc["ports"] for name, svc in SERVICES.items() if svc.get("ports")}
    assert published.pop("frontend") == [WEB_PORT]
    assert published.pop("caddy") == CADDY_PORTS
    assert published, "no other service publishes a port; the check below would pass on nothing"
    for name, ports in published.items():
        for port in ports:
            assert port.startswith("127.0.0.1:"), f"{name} publishes {port!r} off loopback"


def test_the_object_store_is_seaweedfs_alone() -> None:
    assert set(COMPOSE["volumes"]) == {
        "tckdb_pgdata",
        "tckdb_seaweedfs",
        "tckdb_caddy_data",
        "tckdb_caddy_config",
    }
    assert sorted({p for svc in SERVICES.values() for p in svc.get("profiles", [])}) == [
        "caddy",
        "cloudflare",
        "mcp",
        "selfhost",
        "worker",
    ]


def test_only_cloudflared_shares_the_host_network() -> None:
    on_host = {name for name, svc in SERVICES.items() if svc.get("network_mode") == "host"}
    assert on_host == {"cloudflared"}


# ---------------------------------------------------------------------------
# Published ports, as Compose renders them
# ---------------------------------------------------------------------------


def _compose_config(project_dir: Path) -> dict:
    """``docker compose config`` for env files in *project_dir*, no --profile."""
    docker = shutil.which("docker")
    if docker is None:
        pytest.fail("docker is not installed, so the rendered compose ports cannot be checked")
    args = [docker, "compose", "-f", str(COMPOSE_FILE), "--project-directory", str(project_dir)]
    for name in (".env.selfhosted", ".env.db-admin"):
        args += ["--env-file", str(project_dir / name)]
    # Only the env files decide; nothing from the caller's shell leaks in.
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(project_dir)}
    result = subprocess.run(
        [*args, "config", "--format", "json"], capture_output=True, text=True, timeout=60, env=env
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["services"]


def _host_ips(services: dict) -> dict[str, set[str]]:
    """Service -> host addresses its ports bind to ("*" for every interface)."""
    return {
        name: {port.get("host_ip", "*") for port in svc["ports"]}
        for name, svc in services.items()
        if svc.get("ports")
    }


def test_data_ports_stay_on_loopback_with_the_web_ui_on_every_interface(tmp_path: Path) -> None:
    (tmp_path / ".env.selfhosted").write_text(
        f"{SECRETS}COMPOSE_PROFILES={ALL_PROFILES}\nTCKDB_WEB_BIND=0.0.0.0\nTCKDB_DOMAIN=tckdb.example.org\n"
    )
    (tmp_path / ".env.db-admin").write_text("")
    services = _compose_config(tmp_path)
    assert {"db", "seaweedfs", "tckdb-api", "frontend", "caddy", "cloudflared", "worker", "tckdb-mcp"} <= services.keys()
    ips = _host_ips(services)
    assert ips.pop("frontend") == {"0.0.0.0"}
    assert ips.pop("caddy") == {"*"}
    assert {"db", "seaweedfs", "tckdb-api"} <= ips.keys()
    assert all(found == {"127.0.0.1"} for found in ips.values()), ips


def test_the_web_ui_defaults_to_loopback(tmp_path: Path) -> None:
    (tmp_path / ".env.selfhosted").write_text(f"{SECRETS}COMPOSE_PROFILES=selfhost\n")
    (tmp_path / ".env.db-admin").write_text("")
    assert _host_ips(_compose_config(tmp_path))["frontend"] == {"127.0.0.1"}


def test_mcp_service_publishes_nothing_and_holds_no_secrets() -> None:
    """The MCP service is reached only through the web UI's proxy and forwards each caller's key."""
    service = SERVICES["tckdb-mcp"]
    assert service["profiles"] == ["mcp"]
    assert service["image"] == "laxzal/tckdb-mcp:${TCKDB_MCP_IMAGE_TAG:-${TCKDB_IMAGE_TAG:-0.4.1}}"
    assert "ports" not in service, "a published port lets a caller choose its own rate-limit address"
    assert "env_file" not in service, "no secret file may reach the MCP service"
    assert "storage" not in (service.get("networks") or ["default"])
    environment = service["environment"]
    assert "TCKDB_API_KEY" not in environment
    assert environment["TCKDB_BASE_URL"] == "http://tckdb-api:8010/api/v1"
    assert environment["TCKDB_MCP_TRUSTED_PROXIES"] == "*"
    assert "TRUSTED_PROXY_HEADER" in environment


# ---------------------------------------------------------------------------
# tckdb_make_env.sh --access, end to end
# ---------------------------------------------------------------------------


def _make_env(out: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(MAKE_ENV), "--yes", "--dir", str(out), *args],
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
        env={k: v for k, v in os.environ.items() if k != "TCKDB_BOOTSTRAP_PASSWORD"},
    )


def _values(path: Path) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if line and not line.startswith("#"))
    return dict(pairs)


SELFHOST = {"db", "seaweedfs", "init", "tckdb-api", "frontend"}

ACCESS_CASES = {
    "local": (
        [],
        {
            "DEPLOYMENT_MODE": "shared_private",
            "TCKDB_PUBLIC_BASE_URL": "http://127.0.0.1:8011/api/v1",
            "COMPOSE_PROFILES": "selfhost",
            "SESSION_COOKIE_SECURE": "true",
        },
        {"TRUSTED_PROXY_HEADER", "TCKDB_WEB_BIND", "TCKDB_DOMAIN", "SESSION_COOKIE_ALLOW_PLAIN_HTTP"},
        SELFHOST,
        "127.0.0.1",
        "--profile selfhost up -d --wait",
    ),
    "lan": (
        ["--lan-address", "192.168.50.10"],
        {
            "DEPLOYMENT_MODE": "shared_private",
            "TCKDB_PUBLIC_BASE_URL": "http://192.168.50.10:8011/api/v1",
            "TCKDB_WEB_BIND": "192.168.50.10",
            "COMPOSE_PROFILES": "selfhost",
            "TRUSTED_PROXY_HEADER": "X-Real-IP",
            "SESSION_COOKIE_SECURE": "false",
            "SESSION_COOKIE_ALLOW_PLAIN_HTTP": "true",
        },
        {"TCKDB_DOMAIN"},
        SELFHOST,
        "192.168.50.10",
        "--profile selfhost up -d --wait",
    ),
    "https": (
        ["--domain", "tckdb.example.org", "--acme-email", "admin@example.org"],
        {
            "DEPLOYMENT_MODE": "hosted_public",
            "TCKDB_PUBLIC_BASE_URL": "https://tckdb.example.org/api/v1",
            "TCKDB_DOMAIN": "tckdb.example.org",
            "TCKDB_ACME_EMAIL": "admin@example.org",
            "COMPOSE_PROFILES": "selfhost,caddy",
            "TRUSTED_PROXY_HEADER": "X-Real-IP",
            "SESSION_COOKIE_SECURE": "true",
        },
        {"TCKDB_WEB_BIND", "SESSION_COOKIE_ALLOW_PLAIN_HTTP"},
        SELFHOST | {"caddy"},
        "127.0.0.1",
        "--profile selfhost --profile caddy up -d --wait",
    ),
    "cloudflare": (
        ["--domain", "tckdb.example.org"],
        {
            "DEPLOYMENT_MODE": "hosted_public",
            "TCKDB_PUBLIC_BASE_URL": "https://tckdb.example.org/api/v1",
            "COMPOSE_PROFILES": "selfhost,cloudflare",
            "TRUSTED_PROXY_HEADER": "CF-Connecting-IP",
            "SESSION_COOKIE_SECURE": "true",
        },
        {"TCKDB_WEB_BIND", "SESSION_COOKIE_ALLOW_PLAIN_HTTP"},
        SELFHOST | {"cloudflared"},
        "127.0.0.1",
        "--profile selfhost --profile cloudflare up -d --wait",
    ),
}


@pytest.mark.parametrize("access", sorted(ACCESS_CASES))
def test_make_env_access_sets_everything_together(tmp_path: Path, access: str) -> None:
    args, expected, absent, services, web_bind, command = ACCESS_CASES[access]
    result = _make_env(tmp_path, "--access", access, *args)
    assert result.returncode == 0, result.stderr
    env = _values(tmp_path / ".env.selfhosted")
    assert {key: env.get(key) for key in expected} == expected
    assert not absent & env.keys(), absent & env.keys()
    assert f"docker compose --env-file .env.selfhosted --env-file .env.db-admin {command}" in result.stdout

    rendered = _compose_config(tmp_path)
    assert set(rendered) == services
    ips = _host_ips(rendered)
    assert ips.pop("frontend") == {web_bind}
    if "caddy" in services:
        assert ips.pop("caddy") == {"*"}
    assert all(found == {"127.0.0.1"} for found in ips.values()), ips


def test_make_env_access_flags_can_be_overridden(tmp_path: Path) -> None:
    result = _make_env(
        tmp_path, "--access", "https", "--domain", "tckdb.example.org",
        "--mode", "shared_private", "--proxy-header", "",
    )
    assert result.returncode == 0, result.stderr
    env = _values(tmp_path / ".env.selfhosted")
    assert env["DEPLOYMENT_MODE"] == "shared_private"
    assert "TRUSTED_PROXY_HEADER" not in env
    assert "TCKDB_ACME_EMAIL" not in env


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--access", "public"], "access must be local, lan, https or cloudflare"),
        (["--access", "lan", "--lan-address", "999.1.1.1"], "must be an IPv4 address"),
        (["--access", "lan", "--lan-address", "tckdb.lab"], "must be an IPv4 address"),
        (["--access", "lan", "--lan-address", "127.0.0.1"], "not 127.0.0.1"),
        (["--access", "lan", "--lan-address", "0.0.0.0"], "not 0.0.0.0"),
        (["--access", "https"], "needs a domain name"),
        (["--access", "cloudflare", "--domain", "https://tckdb.example.org"], "without http://"),
        (["--access", "https", "--domain", "tckdb.example.org", "--acme-email", "nobody"], "not an email"),
    ],
)
def test_make_env_rejects_bad_access_settings(tmp_path: Path, args: list[str], message: str) -> None:
    result = _make_env(tmp_path, *args)
    assert result.returncode == 2, result.stdout
    assert message in result.stderr
    assert not (tmp_path / ".env.selfhosted").exists()


@pytest.mark.parametrize(
    ("args", "warned"),
    [
        (["--access", "lan", "--lan-address", "192.168.50.10"], False),
        (["--access", "https", "--domain", "tckdb.example.org"], False),
        (["--access", "https", "--domain", "tckdb.example.org", "--set", "TCKDB_IMAGE_TAG=0.2.0"], True),
        (["--access", "lan", "--lan-address", "192.168.50.10", "--set", "TCKDB_IMAGE_TAG=0.3.0"], False),
        (["--access", "cloudflare", "--domain", "tckdb.example.org"], False),
        ([], False),
    ],
)
def test_make_env_says_lan_and_https_need_an_image_newer_than_0_2_0(
    tmp_path: Path, args: list[str], warned: bool
) -> None:
    result = _make_env(tmp_path, *args)
    assert result.returncode == 0, result.stderr
    assert ("needs an image newer than 0.2.0" in result.stdout) is warned


@pytest.mark.parametrize(
    ("address", "public"),
    [("192.168.50.10", False), ("10.0.0.4", False), ("172.20.1.2", False), ("100.101.102.103", False),
     ("203.0.113.10", True), ("172.32.0.1", True)],
)
def test_make_env_warns_about_a_public_lan_address(tmp_path: Path, address: str, public: bool) -> None:
    result = _make_env(tmp_path, "--access", "lan", "--lan-address", address)
    assert result.returncode == 0, result.stderr
    assert (f"warning: {address} is a public address" in result.stdout) is public


# ---------------------------------------------------------------------------
# Caddy
# ---------------------------------------------------------------------------


def test_caddy_replaces_x_real_ip_and_proxies_to_the_web_ui() -> None:
    text = CADDYFILE.read_text()
    assert "reverse_proxy frontend:8080 {\n\t\theader_up X-Real-IP {remote_host}\n\t}" in text
    caddy = SERVICES["caddy"]
    assert "./deploy/caddy/Caddyfile:/etc/caddy/Caddyfile:ro" in caddy["volumes"]
    assert caddy["depends_on"] == {"frontend": {"condition": "service_healthy"}}
    assert caddy["image"].startswith("caddy:") and "@sha256:" in caddy["image"]
    assert "networks" not in caddy, "caddy belongs on default only, never on storage"


def _caddy_entrypoint() -> str:
    entrypoint = SERVICES["caddy"]["entrypoint"]
    assert entrypoint[:2] == ["/bin/sh", "-c"], entrypoint
    return entrypoint[2].replace("$$", "$")


def _run_caddy_entrypoint(tmp_path: Path, env: dict[str, str]) -> tuple[subprocess.CompletedProcess, Path, Path]:
    """Run the compose entrypoint with stand-ins for ``caddy`` and ``sleep``.

    The ``caddy`` stand-in records its arguments and the TCKDB_CADDY_TLS it
    was started with; ``sleep`` records its argument instead of waiting.
    """
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    caddy_log, sleep_log = tmp_path / "caddy.log", tmp_path / "sleep.log"
    (bindir / "caddy").write_text(
        f'#!/bin/sh\necho "caddy $*" >> "{caddy_log}"\necho "TCKDB_CADDY_TLS=[$TCKDB_CADDY_TLS]" >> "{caddy_log}"\n'
    )
    (bindir / "sleep").write_text(f'#!/bin/sh\necho "$*" >> "{sleep_log}"\n')
    for stub in bindir.iterdir():
        stub.chmod(0o755)
    result = subprocess.run(
        ["sh", "-c", _caddy_entrypoint()],
        env={"PATH": f"{bindir}:{os.environ['PATH']}", **env},
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result, caddy_log, sleep_log


def _caddy_substitute(text: str, env: dict[str, str]) -> str:
    """Caddy's parse-time ``{$VAR}`` / ``{$VAR:default}``: the default applies only when VAR is unset."""
    return re.sub(
        r"\{\$([A-Za-z0-9_]+)(?::([^}]*))?\}",
        lambda m: env[m.group(1)] if m.group(1) in env else (m.group(2) or ""),
        text,
    )


@pytest.mark.parametrize(
    ("settings", "snippet"),
    [
        ("", "acme"),
        ("TCKDB_ACME_EMAIL=admin@example.org\n", "acme_email"),
        ("TCKDB_ACME_EMAIL=admin@example.org\nTCKDB_TLS=internal\n", "internal"),
        ("TCKDB_TLS=internal\n", "internal"),
    ],
)
def test_every_tls_choice_starts_caddy_on_a_defined_snippet(tmp_path: Path, settings: str, snippet: str) -> None:
    (tmp_path / ".env.selfhosted").write_text(
        f"{SECRETS}COMPOSE_PROFILES=selfhost,caddy\nTCKDB_DOMAIN=tckdb.example.org\n{settings}"
    )
    (tmp_path / ".env.db-admin").write_text("")
    # Exactly what the container is given, empty values included.
    container_env = _compose_config(tmp_path)["caddy"]["environment"]
    result, caddy_log, _ = _run_caddy_entrypoint(tmp_path, container_env)
    assert result.returncode == 0, result.stderr
    assert caddy_log.read_text().splitlines() == [
        "caddy run --config /etc/caddy/Caddyfile --adapter caddyfile",
        f"TCKDB_CADDY_TLS=[{snippet}]",
    ]
    # The import line, resolved the way Caddy resolves it, names a snippet the Caddyfile defines.
    caddyfile = _caddy_substitute(CADDYFILE.read_text(), {**container_env, "TCKDB_CADDY_TLS": snippet})
    imports = re.findall(r"^\s*import (\S+)\s*$", caddyfile, flags=re.M)
    assert imports == [f"tls_{snippet}"]
    assert f"\n(tls_{snippet}) {{\n" in caddyfile


def test_caddy_refuses_an_unknown_tls_choice(tmp_path: Path) -> None:
    result, caddy_log, sleep_log = _run_caddy_entrypoint(
        tmp_path, {"TCKDB_DOMAIN": "tckdb.example.org", "TCKDB_CADDY_TLS": "letsencrypt"}
    )
    assert result.returncode == 78
    assert "TCKDB_TLS must be empty or internal, got 'letsencrypt'" in result.stderr
    assert not caddy_log.exists()
    assert sleep_log.read_text() == "60\n"


@pytest.mark.parametrize("domain", ["", "tckdb.example.org"])
def test_caddy_refuses_to_start_without_a_domain(tmp_path: Path, domain: str) -> None:
    result, caddy_log, sleep_log = _run_caddy_entrypoint(tmp_path, {"TCKDB_DOMAIN": domain})
    if domain:
        assert result.returncode == 0, result.stderr
        assert caddy_log.read_text().splitlines()[0] == "caddy run --config /etc/caddy/Caddyfile --adapter caddyfile"
        assert not sleep_log.exists()
    else:
        assert result.returncode == 78
        assert "caddy: TCKDB_DOMAIN is not set" in result.stderr
        assert not caddy_log.exists()
        # It waits before exiting, so a restart policy does not loop it hot.
        assert sleep_log.read_text() == "60\n"


def test_caddy_has_a_healthcheck_for_up_wait() -> None:
    check = SERVICES["caddy"]["healthcheck"]
    assert check["test"] == ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:2019/config/"]


# ---------------------------------------------------------------------------
# The frontend image: X-Real-IP from its own networks only
# ---------------------------------------------------------------------------

ROUTES = (
    "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
    "eth0\t00000000\t010012AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
    "eth0\t000012AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
    "eth1\t000B000A\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n"
    "eth1\t0000A8C0\t010B000A\t0003\t0\t0\t0\t00FFFFFF\t0\t0\t0\n"
)


def test_real_ip_list_holds_the_containers_own_subnets(tmp_path: Path) -> None:
    routes, out = tmp_path / "route", tmp_path / "real_ip_from.conf"
    routes.write_text(ROUTES)
    out.write_text("")
    result = subprocess.run(
        ["sh", str(REAL_IP_SCRIPT), str(routes), str(out)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    # The default route and the route through a gateway are not this container's networks.
    assert out.read_text() == "set_real_ip_from 172.18.0.0/16;\nset_real_ip_from 10.0.11.0/24;\n"


def test_real_ip_list_that_cannot_be_written_leaves_nginx_starting(tmp_path: Path) -> None:
    routes = tmp_path / "route"
    routes.write_text(ROUTES)
    result = subprocess.run(
        ["sh", str(REAL_IP_SCRIPT), str(routes), str(tmp_path / "missing" / "real_ip_from.conf")],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0
    assert "X-Real-IP is accepted from no address" in result.stderr


def test_nginx_replaces_x_real_ip_unless_the_peer_is_trusted() -> None:
    conf = (FRONTEND / "nginx.conf").read_text()
    assert "include /etc/nginx/tckdb/real_ip_from.conf;" in conf
    assert "real_ip_header X-Real-IP;" in conf
    assert "proxy_set_header X-Real-IP $remote_addr;" in conf
    assert "$http_x_real_ip" not in conf, "a client-sent X-Real-IP must never be copied through as is"
    assert "real_ip_recursive on" not in conf
    dockerfile = (FRONTEND / "Dockerfile").read_text()
    assert "COPY --chown=101:0 real_ip_from.conf /etc/nginx/tckdb/real_ip_from.conf" in dockerfile
    assert "COPY --chmod=755 scripts/ops/real_ip_from.sh /docker-entrypoint.d/15-tckdb-real-ip-from.sh" in dockerfile
    placeholder = (FRONTEND / "real_ip_from.conf").read_text().splitlines()
    assert [line for line in placeholder if line.strip() and not line.startswith("#")] == []
    assert REAL_IP_SCRIPT.stat().st_mode & stat.S_IXUSR


def test_nginx_routes_mcp_without_overriding_forwarded_headers() -> None:
    """``/mcp`` inherits the server-level X-Real-IP and Host, so it may set no header of its own."""
    conf = (FRONTEND / "nginx.conf").read_text()
    assert "set $tckdb_mcp_upstream tckdb-mcp;" in conf
    match = re.search(r"location = /mcp \{(?P<body>[^}]*)\}", conf)
    assert match, "nginx.conf has no `location = /mcp` block"
    body = match.group("body")
    assert "proxy_pass http://$tckdb_mcp_upstream:8020;" in body
    assert "proxy_set_header" not in body, "a proxy_set_header here stops /mcp inheriting X-Real-IP"
    assert "proxy_buffering off;" in body
    assert conf.index("location = /mcp") < conf.index("location / {")
