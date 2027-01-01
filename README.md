# Telegram Voice Streamer

**Your Telegram voice chats, your music, your infrastructure.**

A self-hosted Python application for streaming music and video in Telegram groups. Manage playback, helper accounts, group permissions and multiple bot instances from one codebase.

[![PyPI](https://img.shields.io/pypi/v/telegram-voice-streamer)](https://pypi.org/project/telegram-voice-streamer/)
[![Python](https://img.shields.io/pypi/pyversions/telegram-voice-streamer)](https://pypi.org/project/telegram-voice-streamer/)
[![CI](https://github.com/dibbed/telegram-voice-streamer/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/dibbed/telegram-voice-streamer/actions/workflows/test.yml)
[![License](https://img.shields.io/github/license/dibbed/telegram-voice-streamer)](LICENSE)

[Quick start](#quick-start-ubuntu-native-installation) · [Install from PyPI](#install-from-pypi) · [Commands](#using-the-bot) · [Documentation](#documentation) · [Report an issue](https://github.com/dibbed/telegram-voice-streamer/issues)

![Telegram Voice Streamer project overview](docs/media/social-preview.png)

> **Alpha release:** available on PyPI as version **0.1.1**. Intended for self-hosted evaluation and development. Live streaming capacity and production uptime are not independently certified.

## What can you do with it?

| Feature | What it means for you |
| --- | --- |
| Music & video | Play supported links and uploaded media in Telegram voice chats. |
| Playback controls | Queue tracks, pause, skip, seek, repeat, adjust volume and playback speed. |
| Helper accounts | Allocate voice-chat sessions from a helper pool with capacity and cooldown tracking. |
| Playback recovery | Persist playback state and recover where the voice stack and media source permit. |
| Multiple instances | Run separate bots with dedicated databases, Redis namespaces and runtime directories. |
| Group management | Configure group roles, playback permissions, administrative panels and subscription credits. |
| Bilingual interface | Use Persian or English commands, menus and administration wizards. |

Useful for community operators and developers who want more control than a hosted music bot offers. No hosted service or account is included.

## Before you install

| Requirement | Details |
| --- | --- |
| Operating system | Linux; native Ubuntu deployment is recommended. WSL is suitable for development and supported package workflows. |
| Python | 3.11 or 3.12 for the Python package. |
| Data services | PostgreSQL and Redis; use a dedicated database and private networking. |
| Media tools | FFmpeg and Opus support. |
| Telegram | Bot token, API ID/hash, Developer user ID and an authorized helper account. |

Keep all tokens, session strings and encryption keys private. The native installer provisions system dependencies; the Python package does not.

## Quick start (Ubuntu, native installation)

Choose this path for a managed server installation with systemd. Read the [native deployment guide](docs/deployment/server_native_deployment.md) first.

```bash
git clone https://github.com/dibbed/telegram-voice-streamer.git
cd telegram-voice-streamer

bash setup_server.sh --help
sudo ./setup_server.sh --instance musicbot-a --path /opt/musicbot-a --no-start
```

The installer prompts for missing settings. Review the generated configuration before starting the service:

```bash
sudoedit /opt/musicbot-a/app/config.env
sudo /opt/musicbot-a/musicbotctl start
sudo /opt/musicbot-a/musicbotctl status
```

Use `musicbotctl` to manage service status, logs, backups and maintenance. Stop and drain workers and verify backups before upgrading or changing the lock backend. For multiple bots, follow the [instance isolation guide](docs/MULTI_INSTANCE_DEPLOYMENT.md).

## Install from PyPI

Choose this path if you already manage PostgreSQL, Redis and FFmpeg yourself. Use a dedicated Linux virtual environment.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install telegram-voice-streamer
python -m pip install --no-deps pyromod==3.1.6
telegram-voice-streamer doctor
```

Pyromod is installed separately because its dependency metadata requests stock Pyrogram. The application uses Kurigram instead. Do not install competing Pyrogram forks in this environment.

Create your own instance configuration:

```bash
telegram-voice-streamer init --instance-root "$HOME/streamer-a" --instance-id streamer-a
```

Edit the generated `config.env`, provision a dedicated database and enter the required Telegram credentials. Then:

```bash
telegram-voice-streamer migrate --config "$HOME/streamer-a/config.env"
telegram-voice-streamer run --config "$HOME/streamer-a/config.env"
```

The migration command modifies the configured database. Back up existing data before running it.

[Complete PyPI setup and compatibility notes](docs/PYPI.md) · [Package on PyPI](https://pypi.org/project/telegram-voice-streamer/)

## Using the bot

After configuring the bot, registering an authorized group and adding a suitable helper, use commands like these in the group. Available actions depend on group permissions.

| Command | Action |
| --- | --- |
| `/play <query or URL>` | Request audio playback. |
| `/vplay <query or URL>` | Request video playback. |
| `/queue` | View queued tracks. |
| `/pause` / `/resume` | Pause or resume playback. |
| `/skip` / `/stop` | Advance or stop playback. |
| `/seek 01:30` | Seek to a specific position. |
| `/loop on` | Enable repeat. |
| `/dev`, `/owner`, `/sudo` | Open authorized administrative panels. |

The full [commands and panels reference](docs/features/commands-and-panels.md) covers permissions, Persian equivalents, group installation, and management features. Availability depends on upstream services, media extractors and account permissions.

## How it works

The bot is an asynchronous Python application with separated Telegram handlers, domain services, repositories and runtime ownership.

```text
Telegram groups & bot commands
            |
Kurigram handlers + authorization
            |
Playback services + helper-account pool
     |               |             |
 PostgreSQL        Redis       PyTgCalls + FFmpeg
 persisted data    coordination   media transport
```

Each configured instance uses its own database, Redis namespace and runtime paths. Shared infrastructure still needs explicit coordination and capacity planning.

[Architecture](docs/architecture/index.md) · [Lock authority](docs/operations/ops_concurrency.md)

## Reliability and limitations

The released code includes transactional queue updates, atomic media transcoding, runtime ownership checks, persisted playback state, and bounded operational probes. The project records reproducible validation rather than advertising unmeasured live-call capacity.

| Validation | Evidence |
| --- | --- |
| Automated application tests | [CI and Nightly](https://github.com/dibbed/telegram-voice-streamer/actions) |
| PostgreSQL / Redis / FFmpeg | [Real-service validation](https://github.com/dibbed/telegram-voice-streamer/actions/runs/47858013761) |
| Independent synthetic workers and database restore | [Reliability audit](docs/operations/production-readiness-audit.md) |
| Python distribution | [Published package](https://pypi.org/project/telegram-voice-streamer/) |

Synthetic workloads are not live voice-chat benchmarks. An exactly-once guarantee across Telegram and database failures, independent live capacity measurements, and prolonged soak testing remain release gates. Experimental hardening changes are tracked separately from published releases.

## Documentation

| I want to… | Read |
| --- | --- |
| Understand the project | [Start here](docs/START_HERE.md) |
| Deploy on Ubuntu | [Native installation and operations](docs/deployment/server_native_deployment.md) |
| Install the Python package | [PyPI setup](docs/PYPI.md) |
| Run multiple bots | [Multi-instance deployment](docs/MULTI_INSTANCE_DEPLOYMENT.md) |
| Learn commands and permissions | [Commands and panels](docs/features/commands-and-panels.md) |
| Configure the application | [Example environment](app/config.env.example) |
| Diagnose an issue | [Operational runbooks](docs/operations/index.md) |
| Inspect reliability evidence | [Production-readiness audit](docs/operations/production-readiness-audit.md) |
| See what changed | [Changelog](CHANGELOG.md) |

## Development

Use Linux with a dedicated environment and system media dependencies. Install the same voice-stack versions used by the package, not the competing PyTgCalls Pyrogram extra.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m pip install --no-deps pyromod==3.1.6
python -m pip install pytest pytest-asyncio aiosqlite fakeredis "python-socks[asyncio]" pysocks

TEST_MODE=1 python -m pytest -q
```

See [test isolation and safety](docs/TESTING_AND_SAFETY.md) before running tests against real services. Never point destructive tests at a deployed database or Redis database.

## Support and contributing

- [Open an issue](https://github.com/dibbed/telegram-voice-streamer/issues) with your version, operating system, reproduction steps and redacted logs.
- Read [contributing guidelines](CONTRIBUTING.md) and [security reporting](SECURITY.md) before sharing configuration or reporting vulnerabilities.

Use only accounts and media you are authorized to access or redistribute. This project is not affiliated with Telegram.

Maintained by **Ali Khalili (Dibbed / ItsDibbed)**.

- [Official website and profile](https://dibbed.github.io/about/)
- [GitHub profile](https://github.com/dibbed)
- [LinkedIn](https://www.linkedin.com/in/itsdibbed/)
- [Telegram](https://t.me/dibbed)

[MIT License](LICENSE)
