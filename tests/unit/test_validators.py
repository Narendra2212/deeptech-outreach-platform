"""Unit tests for validators."""
import pytest

from src.utils.validators import (
    validate_url, normalize_url, normalize_email, normalize_domain,
    generate_slug, extract_domain_from_email
)


class TestValidateURL:
    def test_valid_http(self):
        assert validate_url("http://example.com") is True

    def test_valid_https(self):
        assert validate_url("https://example.com/path") is True

    def test_invalid_url(self):
        assert validate_url("not-a-url") is False

    def test_empty_url(self):
        assert validate_url("") is False


class TestNormalizeEmail:
    def test_lowercase(self):
        assert normalize_email("Test@Example.COM") == "test@example.com"

    def test_strip(self):
        assert normalize_email("  test@example.com  ") == "test@example.com"


class TestGenerateSlug:
    def test_basic(self):
        assert generate_slug("Hello World") == "hello-world"

    def test_special_chars(self):
        assert generate_slug("Hello @ World!") == "hello-world"

    def test_multiple_spaces(self):
        assert generate_slug("Hello    World") == "hello-world"


class TestExtractDomain:
    def test_from_email(self):
        assert extract_domain_from_email("test@example.com") == "example.com"

    def test_invalid_email(self):
        assert extract_domain_from_email("not-an-email") is None
