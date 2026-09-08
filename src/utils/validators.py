"""Validation utilities."""
import re
from urllib.parse import urlparse

import phonenumbers
from email_validator import validate_email as validate_email_lib, EmailNotValidError


def validate_url(url: str) -> bool:
    """Validate URL format."""
    try:
        result = urlparse(url)
        return all([result.scheme, result.netloc])
    except Exception:
        return False


def normalize_url(url: str) -> str:
    """Normalize URL."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url.rstrip("/")


def normalize_email(email: str) -> str:
    """Normalize email address."""
    try:
        validated = validate_email_lib(email)
        return validated.email
    except EmailNotValidError:
        return email.lower().strip()


def normalize_domain(domain: str) -> str:
    """Normalize domain name."""
    domain = domain.lower().strip()
    domain = domain.replace("www.", "")
    domain = domain.rstrip("/")
    if domain.startswith(("http://", "https://")):
        parsed = urlparse(domain)
        domain = parsed.netloc
    return domain


def normalize_phone(phone: str, country: str = "US") -> str | None:
    """Normalize phone number."""
    try:
        parsed = phonenumbers.parse(phone, country)
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(
                parsed, phonenumbers.PhoneNumberFormat.E164
            )
    except phonenumbers.NumberParseException:
        pass
    return None


def generate_slug(name: str) -> str:
    """Generate URL-friendly slug from name."""
    slug = re.sub(r"[^\w\s-]", "", name.lower())
    slug = re.sub(r"[-\s]+", "-", slug)
    return slug.strip("-")


def extract_domain_from_email(email: str) -> str | None:
    """Extract domain from email address."""
    try:
        validated = validate_email_lib(email)
        return validated.domain
    except EmailNotValidError:
        if "@" in email:
            return email.split("@")[1].lower()
    return None
