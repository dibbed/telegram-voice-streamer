# Contributing

Open an issue describing the actual behavior, expected behavior, reproduction steps, and the relevant dependency versions. Remove all Telegram credentials, session strings, phone numbers, private chat identifiers, and database connection strings from logs.

- Keep changes scoped; add regression tests for defects.
- Run `TEST_MODE=1 python -m pytest -q` with the isolated test configuration described in the README.
- Use only disposable databases and Redis instances for real-service tests. Never use a production database or real Telegram credentials in CI.
- Preserve instance isolation, callback authorization, migration compatibility and existing public commands.
- Document behavior changes, dependency changes, operational migration requirements, and tests not run.

Passing mocked tests is not evidence of live playback capacity or production availability.
