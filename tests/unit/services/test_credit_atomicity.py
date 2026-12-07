"""Credit service atomicity tests using mocks (no separate DB engine)."""
from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./.pytest-test-mode.db")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("BOT_TOKEN", "test")
os.environ.setdefault("API_ID", "12345")
os.environ.setdefault("API_HASH", "testhash")
os.environ.setdefault("DEVELOPER_ID", "123456789")


@pytest.mark.asyncio
class TestCreditLockContract:
    async def test_charge_acquires_and_releases_lock(self):
        """CreditService.charge must use acquire_lock/release_lock."""
        from app.services import credit_service as cs_mod

        with patch.object(cs_mod, "acquire_lock", new_callable=AsyncMock, return_value="tok") as mock_acq, \
             patch.object(cs_mod, "release_lock", new_callable=AsyncMock, return_value=True) as mock_rel, \
             patch.object(cs_mod, "async_session") as mock_ss, \
             patch.object(cs_mod, "invalidate_credit", new_callable=AsyncMock), \
             patch.object(cs_mod, "set_credit_cached", new_callable=AsyncMock), \
             patch.object(cs_mod, "_clear_expired_pending_marker", new_callable=AsyncMock), \
             patch.object(cs_mod, "track_event", new_callable=AsyncMock):

            mock_session = AsyncMock()
            mock_session.__aenter__ = AsyncMock(return_value=mock_session)
            mock_session.__aexit__ = AsyncMock(return_value=False)
            mock_session.begin = MagicMock(return_value=AsyncMock(__aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False)))
            mock_result = MagicMock()
            mock_result.scalar_one_or_none.return_value = None
            mock_session.execute = AsyncMock(return_value=mock_result)
            mock_session.add = MagicMock()
            mock_session.flush = AsyncMock()
            mock_session.refresh = AsyncMock()
            mock_ss.return_value = mock_session

            from app.services.credit_service import CreditService
            from app.config.settings import settings
            from app.utils.redis_keys import credit_lock_key
            credit = await CreditService.charge(-999, "group", 5, operated_by=settings.DEVELOPER_ID)
            assert credit.credit_days == 5
            assert credit.total_charged == 5
            assert mock_session.add.call_count == 2  # credit and audit history
            mock_session.flush.assert_awaited_once()
            mock_session.refresh.assert_awaited_once_with(credit)
            mock_acq.assert_awaited_once()
            mock_rel.assert_awaited_once_with(credit_lock_key(-999, "group"), "tok")

    async def test_deduct_acquires_lock(self):
        """CreditService.deduct must acquire lock."""
        from app.services import credit_service as cs_mod

        with patch.object(cs_mod, "acquire_lock", new_callable=AsyncMock, return_value=None):
            from app.services.credit_service import CreditService
            with pytest.raises(RuntimeError, match="Could not acquire"):
                await CreditService.deduct(-998, 1, operated_by=123456789)


@pytest.mark.asyncio
class TestCreditServiceI18n:
    async def test_credit_i18n_keys(self):
        from app.utils.i18n import t
        keys = [
            "credit.charged", "credit.deducted", "credit.insufficient_wallet",
            "credit.update_charge_success", "credit.expired", "credit.warning_24h",
        ]
        for k in keys:
            val = t("fa", k, amount=1, chat_title="x", days=1, chat_id=1, remaining_days=1)
            assert "[missing:" not in val, f"Missing key: {k}"
