"""Verify wheel and sdist include application resources, not private runtime files."""
from pathlib import Path, PurePosixPath
import tarfile
import zipfile

root = Path(__file__).resolve().parents[1]
dist = root / "dist"
wheel, = dist.glob("*.whl")
sdist, = dist.glob("*.tar.gz")
with zipfile.ZipFile(wheel) as archive:
    wheel_paths = set(archive.namelist())
with tarfile.open(sdist) as archive:
    source_paths = {"/".join(PurePosixPath(n).parts[1:]) for n in archive.getnames()}
required = {
    "app/cli.py", "app/main.py", "app/alembic.ini", "app/config.env.example",
    "app/database/migrations/env.py", "app/database/migrations/script.py.mako",
    "app/resources/i18n/manifest.json",
}
required.update(str(p.relative_to(root).as_posix()) for p in (root / "app" / "database" / "migrations" / "versions").glob("*.py"))
required.update(str(p.relative_to(root).as_posix()) for p in (root / "app" / "resources" / "i18n").rglob("*.json"))
required.update(str(p.relative_to(root).as_posix()) for p in (root / "app" / "assets").glob("*.json"))
for label, names in (("wheel", wheel_paths), ("sdist", source_paths)):
    missing = required - names
    assert not missing, f"{label} missing resources: {sorted(missing)}"
    forbidden = [n for n in names if PurePosixPath(n).name in {".env", "config.env"} or PurePosixPath(n).suffix in {".session", ".db", ".sqlite", ".sqlite3", ".pem", ".key", ".log"} or any(part in {"sessions", "downloads", "logs", "var"} for part in PurePosixPath(n).parts)]
    assert not forbidden, f"{label} contains private runtime files: {forbidden}"
print(f"Verified {len(required)} required application files in wheel and sdist.")
