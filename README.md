# Telegram Voice Streamer

[![CI](https://github.com/dibbed/telegram-voice-streamer/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/dibbed/telegram-voice-streamer/actions/workflows/test.yml)
[![Nightly tests](https://github.com/dibbed/telegram-voice-streamer/actions/workflows/nightly.yml/badge.svg?branch=main)](https://github.com/dibbed/telegram-voice-streamer/actions/workflows/nightly.yml)
[![License: MIT](https://img.shields.io/github/license/dibbed/telegram-voice-streamer)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/telegram-voice-streamer)](https://pypi.org/project/telegram-voice-streamer/)

Self-hosted Telegram music and video streaming bot for voice chats, with helper-account pooling, playback recovery, group administration, and subscription-credit management. Written in asynchronous Python using Kurigram, PyTgCalls, PostgreSQL, Redis and FFmpeg.

**Project status:** active development. Automated tests cover substantial behavior, but mock-based results are not a production SLA, security certification, or capacity benchmark. Live Telegram playback and infrastructure fault-injection require a separate staging environment. See [validation](docs/operations/validation.md) and [staging](docs/deployment/staging_validation.md).

[Native Ubuntu setup](docs/deployment/server_native_deployment.md) · [PyPI alpha package](docs/PYPI.md) · [Commands and panels](docs/features/commands-and-panels.md)

![Telegram Voice Streamer overview card](docs/media/social-preview.png)

For the application package, install into a dedicated Linux Python 3.11/3.12 environment. Read the [PyPI prerequisites](docs/PYPI.md), including the explicit Pyromod installation and database/media dependencies, before attempting playback. The native installer remains the recommended deployment path. No hosted bot or live capacity guarantee is implied.

## What it does

- Play audio and video from supported URLs, uploaded media, and configured radio/TV catalogs; manage queues, repeat, favorites, and playback controls.
- Allocate Telegram helper sessions, track capacity and cooldowns, and restore playback after interruptions where supported by the upstream voice stack.
- Run multiple independent bot instances with dedicated PostgreSQL databases, instance-scoped Redis keys, separate runtime directories and process ownership checks.
- Manage group roles, scoped administrative panels, Developer-authorized credit operations, broadcasts, and call-security settings.
- Provide English and Persian interfaces, administrative wizards, and operational diagnostics.

Media availability depends on upstream services, regional restrictions, account permissions, and installed extractors. Use only accounts and media you are authorized to access or redistribute. This project is not affiliated with Telegram.

## Architecture

```text
Telegram bot / helper accounts
        |
Kurigram handlers + authorization
        |
Domain services ---- playback / FFmpeg / PyTgCalls
        |
Repositories ---- PostgreSQL
        |
Redis ---- state, cache, locks and scheduling coordination
```

See [architecture](docs/architecture/index.md), [multi-instance deployment](docs/MULTI_INSTANCE_DEPLOYMENT.md), [roles and commands](docs/features/commands-and-panels.md), and [lock authority](docs/operations/ops_concurrency.md).

## Quick start (Ubuntu, native installation)

The native installer is the documented deployment path. You need a Telegram bot token, API ID/hash, a Developer Telegram user ID, and a suitable helper account. Keep credentials private. Read the [multi-instance runbook](docs/MULTI_INSTANCE_DEPLOYMENT.md) before installation.

```bash
git clone https://github.com/dibbed/telegram-voice-streamer.git
cd telegram-voice-streamer

# Inspect the installer options without installing anything
bash setup_server.sh --help

# Provision a dedicated instance without starting it
sudo ./setup_server.sh --instance musicbot-a --path /opt/musicbot-a --no-start

# Review the generated configuration; the installer prompts for missing values
sudoedit /opt/musicbot-a/app/config.env

# Start only after reviewing the configuration and prerequisites
sudo /opt/musicbot-a/musicbotctl start
```

Use the [native deployment guide](docs/deployment/server_native_deployment.md) for upgrades, backups, logs, and diagnostics. Do not mix the legacy Docker examples with the native instance layout. Container deployment is not validated as a production path.

**Upgrade warning:** stop/drain all workers of an instance before deploying the new advisory-lock identity or changing `DISTRIBUTED_LOCK_BACKEND`. Redis outages now fail closed rather than switching lock authorities. Keep Redis available even in explicitly configured PostgreSQL lock mode.

## Python package

See [PyPI package installation](docs/PYPI.md) for the application package, explicit configuration, migration and runtime CLI. The native installer remains the documented deployment path.

## Development and testing

Python 3.11 and 3.12 are CI targets. The native installer uses its own supported Python and voice dependencies. Install FFmpeg, Opus, compiler prerequisites, and the project's Python dependencies in a dedicated environment.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
python -m pip install -r requirements.txt
python -m pip install --no-deps pyromod
python -m pip install "py-tgcalls[pyrogram]"
python -m pip install --no-deps --force-reinstall https://github.com/KurimuzonAkuma/pyrogram/archive/dev.zip
python -m pip install pytest pytest-asyncio aiosqlite fakeredis "python-socks[asyncio]" pysocks

# Default isolated test environment (no real bot credentials)
TEST_MODE=1 python -m pytest -q
```

CI and Nightly report actual workflow status and upload JUnit results when available. The [real-service workflow](.github/workflows/service-validation.yml) exercises disposable PostgreSQL migrations, advisory and Redis lock contention, and synthetic FFmpeg audio; it does not connect to Telegram. They do not measure throughput, supported simultaneous calls, or test coverage percentages. To run real-service integration checks, use a **disposable** database and Redis server: [testing and safety](docs/TESTING_AND_SAFETY.md).

## Documentation

[Production readiness and reliability audit](docs/operations/production-readiness-audit.md): controlled workloads, failure probes, residual risks, and proposed beta release gates.

| Area | Guide |
| --- | --- |
| Configuration | [Example environment](app/config.env.example) |
| Commands and panels | [Feature documentation](docs/features/index.md) |
| Database and schema | [Models and migrations](docs/DATABASE_AND_SCHEMA.md) |
| Redis | [Cache and key isolation](docs/REDIS_AND_CACHE.md) |
| Subscription credits | [Credit source of truth](docs/CREDIT_SOURCE_OF_TRUTH.md) |
| Troubleshooting | [Operational runbooks](docs/operations/index.md) |
| Project history | [Changelog](CHANGELOG.md) |

## Contributing and security

Bug reports and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) before sharing logs or configuration.

Maintained by [Ali Khalili (@dibbed)](https://github.com/dibbed). Licensed under [MIT](LICENSE).


[Start here: use cases, examples and limitations](docs/START_HERE.md)
