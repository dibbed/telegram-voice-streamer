"""CLI setup regression tests without external connections."""
from pathlib import Path
import base64

import pytest

from app.cli import _init, _configure


def test_init_generates_private_distinct_keys_without_overwriting(tmp_path: Path):
    cfg = _init(tmp_path / "instance", "test-package")
    original = cfg.read_text(encoding="utf-8")
    keys = [line.split("=", 1)[1] for line in original.splitlines() if line.startswith(("HELPER_SESSION_KEY_CURRENT=", "YOUTUBE_COOKIE_KEY_CURRENT=", "FAST_CREAT_TOKEN_KEY_CURRENT="))]
    assert len(set(keys)) == 3
    assert all(len(base64.urlsafe_b64decode(key)) == 32 for key in keys)
    assert "INSTANCE_ID=test-package" in original
    with pytest.raises(FileExistsError):
        _init(cfg.parent, "test-package")
    assert cfg.read_text(encoding="utf-8") == original


def test_init_rejects_bad_instance_id(tmp_path):
    with pytest.raises(ValueError):
        _init(tmp_path / "invalid", "../../escape")
    assert not (tmp_path / "invalid").exists()


def test_configure_rejects_unconfigured_database(tmp_path):
    cfg = _init(tmp_path / "instance", "test-package")
    with pytest.raises(ValueError, match="dedicated PostgreSQL"):
        _configure(cfg)
