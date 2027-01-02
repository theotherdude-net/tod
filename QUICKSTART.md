# Quick Start

For a new installation, follow the steps below. For an existing installation, [follow the upgrade instructions for your current version](docs/DEPLOYMENT.md#updating) before starting the new services.

For a fresh server, you can [copy the install instructions for your AI agent](https://theotherdude.net/agents/#install). Once TOD is running, [connect the experimental local AI companion](docs/10/local-agent.md) to ask about your devices and alerts.

## Prerequisites

- An x86-64 Linux server with internet access for the first build
- **Docker Engine 24+** with BuildKit and **Docker Compose** 2.17 or later
- **Python 3.10+** (for the setup wizard)
- **Git**

## Install

On a fresh, isolated Linux host, open [TOD releases](https://github.com/theotherdude-net/tod/releases) and select the matching V10 release. Under **Assets**, save `tod-10.0.2.tar.gz` and `tod-10.0.2.tar.gz.sha256` in an empty directory. Skip GitHub’s automatic **Source code** links.

Check the digest in the checksum file against an independently trusted SHA-256 for this release. Run each step in that directory only if the previous one succeeded. If either file is missing or verification fails, stop.

```bash
sha256sum -c tod-10.0.2.tar.gz.sha256
tar -xzf tod-10.0.2.tar.gz
cd tod-10.0.2
python3 setup.py
```

Choose **Customize** and then **Build from source** to build this archive. Choose **Recommended** if you have access to the matching pre-built images in GitHub Container Registry. If setup reports an error, [retry the failed step](docs/10/install-and-upgrade.md#if-setup-stops) with the original settings.

Once the matching tag is published, Git is an alternative to the archive.

```bash
git clone --branch v10.0.2 --depth 1 https://github.com/theotherdude-net/tod.git
cd tod
python3 setup.py
```

On a fresh installation the wizard saves the generated administrator password as `FIRST_ADMIN_PASSWORD` in the protected `.env.prod`. Retrieve it privately. Finish HTTPS before signing in. Setup saves web server drafts in `proxy-drafts/`. A fresh host with the stock Caddy welcome page can opt into [Caddy activation](docs/10/install-and-upgrade.md#choose-your-web-server). For other setups, review and apply the draft yourself.

The optional [collector](docs/10/collector.md#turn-the-collector-on) receives syslog, SNMP traps and traffic flows. Press Enter to leave it off. You can add it later with `python3 setup.py --collector`.

The wizard completes these steps on the application host.

1. Generates production credentials and writes `.env.prod`.
2. Builds missing local PostgreSQL, Redis, OpenBao and WireGuard images. The first build needs network access and can take several minutes. Smaller hosts can [preload verified builds](docs/DEPLOYMENT.md#dependency-images).
3. Initializes OpenBao, pulls or builds the five application images and runs migrations.
4. Starts the stack and checks readiness.

Protect `.env.prod` and its backups. Follow the [backup and restore procedure](docs/DEPLOYMENT.md#backup-and-restore) before you rely on stored credentials.

## First Login

Once the stack is running:

1. Open the URL shown by the setup wizard in your browser.
2. Log in with the admin credentials created during setup.
3. Enroll in Secret Key sign-in. Use HTTPS for initial login and recovery.
4. **Save your Emergency Kit PDF.** You need this to log in from new browsers or devices.
5. Follow the Setup Wizard to create your first organization and add your first device.

## Adding Your First Device

You need:

- The device's **management IP address**
- **API port** — default is 8729 (the RouterOS API-SSL service must be enabled: IP > Services > api-ssl)
- **RouterOS credentials** — a username and password with API access

The platform connects to devices using the RouterOS binary API over TLS. No SNMP configuration is needed.

## What's Next

- [User Guide](docs/USER-GUIDE.md) — full walkthrough of all features
- [Deployment Guide](docs/DEPLOYMENT.md) — production deployment, TLS, backups
- [Configuration](docs/CONFIGURATION.md) — environment variables and tuning
- [Architecture](docs/ARCHITECTURE.md) — system design and data flows
