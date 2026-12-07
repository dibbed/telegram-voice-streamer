# Telegram Voice Streamer

Self-hosted Telegram music and video streaming bot with MTProto helper-account pools, group administration, playback recovery and subscription-credit management. The initial PyPI release is an alpha application distribution, not a hosted service or a drop-in SDK.

## Requirements

- Linux (Ubuntu or WSL), Python 3.11 or 3.12.
- PostgreSQL 16, Redis 7, FFmpeg and Opus support. Provision a dedicated database and private Redis networking.
- A Telegram bot token, API ID/hash, developer user ID and a suitable helper account.
- A dedicated virtual environment: the application retains its existing internal `app` package name.

## Install

On Linux, install the system prerequisites first. Then:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install telegram-voice-streamer
python -m pip install --no-deps pyromod==3.1.6
telegram-voice-streamer doctor
```

Pyromod's upstream dependency metadata requires stock Pyrogram. The application uses Kurigram instead (which provides the same import namespace), so Pyromod must be installed without its dependencies. Do not install stock Pyrogram or PyrogramMod alongside Kurigram. As a result, `pip check` may report Pyromod's missing Pyrogram metadata dependency even when the compatible fork is installed.

## Configure and run

```bash
telegram-voice-streamer init --instance-root "$HOME/streamer-a" --instance-id streamer-a
# Edit the generated config.env, fill in credentials, and configure a dedicated database.
telegram-voice-streamer migrate --config "$HOME/streamer-a/config.env"
telegram-voice-streamer run --config "$HOME/streamer-a/config.env"
```

The migration command changes the database you explicitly configure. Back up existing data and stop old workers before an upgrade. Never run two instances against the same database. The CLI does not install PostgreSQL, Redis, FFmpeg, systemd services or a Telegram helper account for you. The generated configuration contains secret keys; keep it private.

For the full native Ubuntu deployment (including systemd), use the [repository installation guide](https://github.com/dibbed/telegram-voice-streamer#quick-start-ubuntu-native-installation). Source checkout and native installer remain the recommended operational deployment path.

## Validation and support

The repository includes automated tests and disposable PostgreSQL/Redis/FFmpeg validation. Neither passing tests nor a PyPI distribution establishes production uptime or live Telegram capacity.

[Repository](https://github.com/dibbed/telegram-voice-streamer) | [Documentation](https://github.com/dibbed/telegram-voice-streamer/tree/main/docs) | [Issues](https://github.com/dibbed/telegram-voice-streamer/issues) | [Security](https://github.com/dibbed/telegram-voice-streamer/security)

MIT licensed.
