# The Other Dude

The Other Dude (TOD) monitors MikroTik routers and SNMP devices on your own server.
It groups related alerts into incidents and shows device readings, logs and configuration changes on one timeline.

## Release 10.0.2

When you add a MikroTik router by address, TOD now asks you to [verify its certificate before the first login](docs/10/devices.md#verify-the-router-before-login). Self-signed certificates work. Existing devices keep their settings.

Already running V10? [Update in place](docs/10/install-and-upgrade.md#update-v10-in-place) after verifying your backup. V10.0.1 and V10.0.2 use the same database schema.

V10 adds optional [passkeys and recovery](docs/10/install-and-upgrade.md#passkeys-and-recovery) and [phone sign-in](docs/10/install-and-upgrade.md#sign-in-a-phone) to the existing web app.

Read the [release notes](docs/10/release-notes.md) before upgrading, then the [version 10 manual](docs/10/manual.md).

## Backup compatibility

Preview and Restore decrypt Git exports before use. If OpenBao cannot encrypt both backup files, the job stops before writing to Git. Check older copies for plaintext.

If you used bundled Grafana, [stop the old container and back up its data before upgrading](docs/DEPLOYMENT.md#monitoring-optional).

---

## Key Features

- **Fleet Management** -- Dashboard with device health, uptime sparklines, virtual-scrolled fleet table, geographic map, and subnet discovery.
- **Configuration pushes** — Template pushes require RouterOS to confirm a successful import and pass a fresh connection check before commit. TOD refuses imports estimated above 100 Safe Mode actions. Direct edits bypass Safe Mode. Restore and rollback reboot the router.
- **Real-Time Monitoring** -- Live CPU, memory, disk, and interface traffic via Server-Sent Events backed by NATS JetStream. Configurable alert rules with email, webhook, and Slack notifications.
- **Authentication** — SRP sign-in sends a proof. The legacy sign-in endpoint receives an email and password. Use HTTPS for both.
- **Multi-Tenant with PostgreSQL RLS** -- Full organization isolation enforced at the database layer. Four roles: super_admin, admin, operator, viewer.
- **Internal certificate authority** — Issue and deploy device certificates over SFTP. Select CA Verified to require certificate verification. Plain API requires an explicit choice.
- **Remote Access** -- WinBox and SSH in the browser for managing devices behind NAT. One-click connection through the WireGuard VPN overlay.
- **WireGuard VPN Onboarding** -- Create device + VPN peer in one transaction. Generates ready-to-paste RouterOS commands for devices behind NAT.
- **PDF Reports** -- Fleet summary, device detail, security audit, and performance reports generated server-side.
- **Command Palette UX** -- Cmd+K quick navigation, keyboard shortcuts, dark/light mode, smooth page transitions, and skeleton loaders throughout.

---

## Architecture

The Go poller reads devices and sends results through NATS JetStream. The API saves the readings in PostgreSQL and streams updates to the browser. [See how the services connect](docs/ARCHITECTURE.md#system-overview), including remote access and the optional collector.

---

## Tech Stack

| Layer | Technology |
|-------|------------|
| Frontend | React 19, TypeScript, TanStack Router and Query, Tailwind CSS 3.4, Vite, nginx |
| Backend | Python 3.12, FastAPI, Pydantic 2, SQLAlchemy 2.0 async, asyncpg, Gunicorn |
| Poller and optional [collector](docs/10/collector.md) | Go 1.26, go-routeros/v3, pgx/v5, nats.go |
| [Browser WinBox](docs/10/remote-access.md#remote-winbox-in-the-browser) | Go worker, MikroTik WinBox, Xpra |
| [Operator terminal](docs/10/remote-access.md#operator-terminal) | Rust, OpenSSH |
| [Remote agent](docs/10/remote-agent.md) | Rust, SQLite, Windows service or Linux systemd |
| Database | PostgreSQL 17 with TimescaleDB and row-level security |
| Cache and locks | Redis 7 |
| Message bus | NATS JetStream |
| Key management | OpenBao Transit |
| VPN | WireGuard |
| Sign-in | SRP-6a, JWT, optional WebAuthn passkeys |
| PDF reports | Jinja2 and WeasyPrint |
| Deployment | Docker Compose or Kubernetes with Helm |

---

**Upgrading to 10.0.2?** Follow the [upgrade guide](docs/DEPLOYMENT.md#updating). Sites on 9.12.4 through 9.15.4 can keep their existing storage. Older releases require additional migration steps. Scheduled SSH backups skip SNMP devices while monitoring continues.

## Quick Start

For a new install, use a fresh x86-64 Linux host with Git, Python 3.10+, Docker Engine 24+, BuildKit and Compose 2.17 or later. Plan for internet access on the first build. You can [preload four dependency images](docs/DEPLOYMENT.md#dependency-images) for PostgreSQL, Redis, OpenBao and WireGuard. Setup still needs to build or pull five application images.

Get the named archive and checksum from **Assets** on the matching [TOD release](https://github.com/theotherdude-net/tod/releases). Verify the [source archive](QUICKSTART.md#install) against its trusted SHA-256 checksum, extract it and run `python3 setup.py` from that directory. Choose **Customize → Build from source** to build the archive on your server. **Recommended** pulls the matching application images from GitHub Container Registry.

If the V10 tag is available, you can use Git to get the same source.

```bash
# Clone and run the setup wizard
git clone --branch v10.0.2 --depth 1 https://github.com/theotherdude-net/tod.git && cd tod
python3 setup.py
```

On a fresh installation the wizard saves the generated administrator password as `FIRST_ADMIN_PASSWORD` in the protected `.env.prod`. Retrieve it privately. Finish HTTPS before signing in. Setup saves web server drafts in `proxy-drafts/`. A fresh host with the stock Caddy welcome page can opt into [Caddy activation](docs/10/install-and-upgrade.md#choose-your-web-server). For other setups, review and apply the draft yourself.

The setup wizard guides you through these steps.

- Pre-flight checks (Docker, ports, RAM)
- Database password configuration
- Cryptographic key generation (JWT, encryption)
- Admin account creation
- SMTP configuration (optional)
- Domain and web server (Caddy, nginx, Apache, HAProxy, Traefik)
- Optional anonymous telemetry (opt-in, disabled by default)
- OpenBao (KMS) bootstrap
- Docker image builds
- Stack startup and health checks

For CI/CD or headless servers, pass `--non-interactive` with the required flags:

```bash
python3 setup.py --non-interactive --build-mode source \
    --generate-postgres-password \
    --domain tod.example.com \
    --admin-email admin@example.com \
    --no-telemetry --yes
```

On first launch, the web UI walks you through enrolling your Secret Key, adding your
first organization, and onboarding your first device.

---

## Documentation

Full documentation is available at [theotherdude.net](https://theotherdude.net).

See the documentation site for screenshots and feature walkthroughs.

See [Firmware upgrades](docs/FIRMWARE.md) for automatic extra-package downloads, cache setup and upgrade limits.

---

## License

[Business Source License 1.1](LICENSE)

| What you manage | License and price (USD) |
| --- | --- |
| Your own or affiliated networks, up to 250 devices | Community · Free |
| Your own or affiliated networks, 251 or more devices | Commercial · $499 once, unlimited devices |
| Customer networks, starting with the first customer | MSP · From $499 per year, unlimited devices |
| Offering TOD as a hosted service or subscriber portal | Not permitted on any plan |

**Commercial updates.** Existing Lifetime keys keep their original device allowance and lifetime updates. New Commercial licenses include 12 months of updates. You can keep using covered versions indefinitely. Renewing updates is optional and costs $149 a year. Renew after a gap and the year starts when you renew, with no back fees.

**MSP plans.** MSP Starter covers 10 customers for $499 a year. Professional covers 50 for $1,499 a year. Unlimited costs $2,999 a year. Extra customers cost $50 each per year until the next plan costs the same or less. Group sites belonging to one customer so they count once.

Each active MSP plan includes individual accounts for up to two named IT staff per managed customer, restricted to that customer’s organization. The two accounts cover all sites combined. Your own staff do not use these seats.

ISPs and WISPs cannot give subscribers access to TOD, even when access is free. No plan allows selling or offering hosted access under any brand.

See [pricing and coverage](docs/10/licensing.md) and the [full license](LICENSE).

For commercial licensing inquiries: [license@theotherdude.net](mailto:license@theotherdude.net)

**Email support.** Commercial and MSP licenses include email support during the update coverage period. For help with installation, licensing or product defects, email [support@theotherdude.net](mailto:support@theotherdude.net). We aim to send a first reply within two business days. Resolution time depends on the issue. Network design, migrations and scheduled calls are available separately for a fee.
