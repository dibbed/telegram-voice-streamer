# Start here: Telegram Voice Streamer

## Who this is for

Operators of authorized Telegram voice-chat bots who want self-hosted media playback and independent instances.

## Three practical use cases

1. Operate an authorized community voice chat using uploaded media and supported URLs.
2. Configure separate helper-account pools and data stores for separate bot instances.
3. Review playback-state recovery, logs and group administration in a private staging environment.

## First experience

Read the [PyPI alpha setup](PYPI.md) and [native deployment guide](deployment/server_native_deployment.md). On a supported Ubuntu environment, inspect `bash setup_server.sh --help` before provisioning. Real playback requires credentials, helper accounts, media tools, dedicated PostgreSQL and Redis. Never share credentials in issue reports.

## Where it fits

The project is an application rather than a low-level call API. Its emphasis is per-instance state, helper pools and administration. A smaller music bot may be easier for one group. Live capacity and upstream availability are not independently measured.

| Reference project | Scope stated in its documentation |
| --- | --- |
| [PyTgCalls](https://github.com/pytgcalls/pytgcalls) | Async client API for Telegram group calls; an upstream dependency |
| [VCBot](https://github.com/xditya/VCBot) | Minimal Telegram voice-chat music bot |

Documentation-based comparison, reviewed 2026-12-07; no comparative latency, quality or security tests were run.

## Inspectable evidence

[Validation scope](operations/validation.md), [commands and panels](features/commands-and-panels.md), [PyPI distribution](https://pypi.org/project/telegram-voice-streamer/).

## Feedback

[Report installation friction or a reproducible issue](https://github.com/dibbed/telegram-voice-streamer/issues/new/choose). Include OS, version, minimal reproduction and expected versus actual behavior. Never include API keys, personal data or production backups.
