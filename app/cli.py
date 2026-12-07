"""Installed-package CLI. Importing it never starts a bot or opens a database."""
from __future__ import annotations

import argparse
import asyncio
import base64
import importlib.metadata
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys

DIST_NAME = "telegram-voice-streamer"


def _version() -> str:
    try:
        return importlib.metadata.version(DIST_NAME)
    except importlib.metadata.PackageNotFoundError:
        return "0.1.1 (source checkout)"


def _fernet_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def _init(root: Path, instance_id: str) -> Path:
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,27}", instance_id):
        raise ValueError("Instance ID must be a lowercase letter followed by up to 27 lowercase letters, digits or hyphens.")
    root = root.expanduser().resolve()
    value = root.as_posix()
    if any(c in value for c in ("\n", "\r", "${")):
        raise ValueError("Choose an instance path without newlines or variable interpolation.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = root / "config.env"
    lines = [
        f"INSTANCE_ID={instance_id}",
        "INSTANCE_ROOT=" + json.dumps(value, ensure_ascii=False),
        "BOT_TOKEN=CHANGE_ME",
        "API_ID=0",
        "API_HASH=CHANGE_ME",
        "DEVELOPER_ID=0",
        "DATABASE_URL=postgresql+asyncpg://streamer:CHANGE_ME@127.0.0.1:5432/streamer",
        "REDIS_URL=redis://127.0.0.1:6379/0",
        "DISTRIBUTED_LOCK_BACKEND=redis",
        "DATABASE_ISOLATION_MODE=database",
        "DB_ALLOW_CREATE_ALL=false",
        "BOT_RELOAD_ENABLED=false",
        "HEALTH_PORT=0",
        "METRICS_PORT=0",
    ]
    for key in ("HELPER_SESSION_KEY_CURRENT", "YOUTUBE_COOKIE_KEY_CURRENT", "FAST_CREAT_TOKEN_KEY_CURRENT"):
        lines.append(f"{key}={_fernet_key()}")
    for key in ("YOUTUBE_COOKIE_FINGERPRINT_KEY", "FAST_CREAT_TOKEN_FINGERPRINT_KEY"):
        lines.append(f"{key}={secrets.token_urlsafe(32)}")
    fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return config


def _doctor() -> bool:
    ok = True
    if sys.platform != "linux":
        print("Runtime is supported on Linux (including WSL).")
        ok = False
    for name in ("Kurigram", "py-tgcalls", "ntgcalls", "pyromod"):
        try:
            print(f"{name}: {importlib.metadata.version(name)}")
        except importlib.metadata.PackageNotFoundError:
            print(f"{name}: missing")
            ok = False
    for name in ("Pyrogram", "pyrogrammod"):
        try:
            importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        print(f"Conflicting distribution installed: {name}. Use a fresh virtual environment.")
        ok = False
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary):
            print(f"{binary}: available")
        else:
            print(f"{binary}: missing")
            ok = False
    if not ok:
        print("See https://github.com/dibbed/telegram-voice-streamer/blob/main/docs/PYPI.md")
    return ok


def _configure(config: Path) -> None:
    from dotenv import dotenv_values
    config = config.expanduser().resolve(strict=True)
    if not config.is_file():
        raise ValueError("Provide a configuration file.")
    values = dotenv_values(config, interpolate=False)
    root = values.get("INSTANCE_ROOT")
    if not root or not Path(root).is_absolute():
        raise ValueError("An explicit absolute INSTANCE_ROOT is required.")
    if not values.get("INSTANCE_ID"):
        raise ValueError("An explicit INSTANCE_ID is required.")
    database = values.get("DATABASE_URL") or ""
    if not database.startswith("postgresql+asyncpg://") or "CHANGE_ME" in database:
        raise ValueError("Configure a dedicated PostgreSQL DATABASE_URL before proceeding.")
    if not values.get("REDIS_URL"):
        raise ValueError("Configure REDIS_URL before proceeding.")
    if (values.get("TEST_MODE") or "").lower() in {"1", "true", "yes"}:
        raise ValueError("TEST_MODE is not supported by the installed runtime CLI.")
    if (values.get("DB_ALLOW_CREATE_ALL") or "").lower() in {"1", "true", "yes"}:
        raise ValueError("Use migrations instead of DB_ALLOW_CREATE_ALL.")
    os.environ["MUSICBOT_ENV_FILE"] = str(config)
    os.environ["MUSICBOT_DOTENV_OVERRIDE"] = "true"
    os.environ["TEST_MODE"] = "0"
    os.environ["DB_ALLOW_CREATE_ALL"] = "false"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=DIST_NAME)
    parser.add_argument("--version", action="version", version=_version())
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Create a new private instance configuration")
    init.add_argument("--instance-root", type=Path, required=True)
    init.add_argument("--instance-id", required=True)
    commands.add_parser("doctor", help="Check local runtime prerequisites without contacting Telegram")
    for action in ("migrate", "run"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--config", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            print(f"Created {_init(args.instance_root, args.instance_id)}. Edit placeholders before running.")
            return 0
        if args.command == "doctor":
            return 0 if _doctor() else 1
        if sys.platform != "linux":
            parser.error("Use Linux or WSL for migrate and run.")
        _configure(args.config)
        if args.command == "migrate":
            from alembic import command
            from alembic.config import Config
            app_dir = Path(__file__).resolve().parent
            cfg = Config(str(app_dir / "alembic.ini"))
            cfg.set_main_option("script_location", str(app_dir / "database" / "migrations").replace("%", "%%"))
            command.upgrade(cfg, "head")
            return 0
        if not _doctor():
            return 1
        from app.main import main as run_bot
        from app.config.settings import settings
        if not settings.BOT_TOKEN or "CHANGE_ME" in settings.BOT_TOKEN or not settings.API_ID or not settings.API_HASH or "CHANGE_ME" in settings.API_HASH or not settings.DEVELOPER_ID:
            parser.error("Fill in the Telegram credentials and developer ID in your configuration.")
        asyncio.run(run_bot())
        return 0
    except (ValueError, FileExistsError, FileNotFoundError) as exc:
        # Do not expose arbitrary settings validation errors or credentials.
        if isinstance(exc, FileExistsError):
            parser.error("Configuration already exists; refusing to overwrite it.")
        if isinstance(exc, FileNotFoundError):
            parser.error("Configuration file not found.")
        parser.error("Invalid configuration or instance identifier. Check the configuration fields and documentation.")


if __name__ == "__main__":
    raise SystemExit(main())
