"""Unit tests for email verification.

``EmailValidator.verify`` is a coroutine. These tests previously called it
synchronously, so every assertion ran against an un-awaited coroutine object
rather than a result. ``asyncio_mode = "auto"`` in ``pyproject.toml`` runs
``async def`` tests directly.

Note: ``verify`` performs a real DNS MX lookup for syntactically valid
addresses, so the cases below that reach that stage depend on network access.
SMTP probing is disabled via ``verify_smtp=False`` so no mail server is ever
contacted.
"""

import pytest

from src.config.constants import EmailStatus
from src.email_verification.validator import EmailValidator


class TestEmailValidator:
    @pytest.fixture
    def validator(self):
        return EmailValidator(verify_smtp=False)

    async def test_valid_email_syntax(self, validator):
        result = await validator.verify("test@example.com")
        assert result.status in [EmailStatus.VALID, EmailStatus.UNKNOWN]
        assert result.email == "test@example.com"

    async def test_invalid_email_syntax(self, validator):
        result = await validator.verify("not-an-email")
        assert result.status == EmailStatus.INVALID
        assert result.confidence == 1.0

    async def test_disposable_email(self, validator):
        result = await validator.verify("test@mailinator.com")
        assert result.status == EmailStatus.DISPOSABLE
        assert result.is_disposable is True

    async def test_role_account(self, validator):
        result = await validator.verify("admin@example.com")
        assert result.is_role_account is True
