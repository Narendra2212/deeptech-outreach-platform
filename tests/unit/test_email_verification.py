"""Unit tests for email verification."""
import pytest

from src.email_verification.validator import EmailValidator, VerificationResult
from src.config.constants import EmailStatus


class TestEmailValidator:
    @pytest.fixture
    def validator(self):
        return EmailValidator(verify_smtp=False)

    def test_valid_email_syntax(self, validator):
        result = validator.verify("test@example.com")
        assert result.status in [EmailStatus.VALID, EmailStatus.UNKNOWN]
        assert result.email == "test@example.com"

    def test_invalid_email_syntax(self, validator):
        result = validator.verify("not-an-email")
        assert result.status == EmailStatus.INVALID
        assert result.confidence == 1.0

    def test_disposable_email(self, validator):
        result = validator.verify("test@mailinator.com")
        assert result.status == EmailStatus.DISPOSABLE
        assert result.is_disposable is True

    def test_role_account(self, validator):
        result = validator.verify("admin@example.com")
        assert result.is_role_account is True
