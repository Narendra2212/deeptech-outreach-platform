"""Email verification with MX, SMTP, and disposable detection."""

import asyncio
import smtplib
from dataclasses import dataclass

import dns.resolver
from email_validator import EmailNotValidError, validate_email

from src.config.constants import EmailStatus
from src.utils.logging import get_logger

logger = get_logger(__name__)


@dataclass
class VerificationResult:
    """Email verification result."""

    email: str
    status: EmailStatus
    confidence: float
    mx_records: list
    smtp_response: str | None
    is_disposable: bool
    is_role_account: bool
    domain: str


class EmailValidator:
    """Comprehensive email verification."""

    ROLE_PREFIXES = {
        "admin",
        "support",
        "info",
        "sales",
        "marketing",
        "contact",
        "help",
        "webmaster",
        "postmaster",
        "hostmaster",
        "abuse",
        "noreply",
        "no-reply",
        "donotreply",
        "team",
        "hello",
        "jobs",
        "careers",
        "press",
        "media",
        "partners",
        "investors",
    }

    DISPOSABLE_DOMAINS = {
        "mailinator.com",
        "tempmail.com",
        "guerrillamail.com",
        "10minutemail.com",
        "throwawaymail.com",
        "fakeinbox.com",
        "yopmail.com",
        "sharklasers.com",
        "getairmail.com",
    }

    def __init__(self, verify_smtp: bool = True, timeout: int = 10):
        self.verify_smtp = verify_smtp
        self.timeout = timeout

    async def verify(self, email: str) -> VerificationResult:
        """Verify email address comprehensively."""
        email = email.lower().strip()

        # Step 1: Syntax validation
        try:
            validation = validate_email(email, check_deliverability=False)
            normalized_email = validation.email
            domain = validation.domain
        except EmailNotValidError:
            return VerificationResult(
                email=email,
                status=EmailStatus.INVALID,
                confidence=1.0,
                mx_records=[],
                smtp_response=None,
                is_disposable=False,
                is_role_account=False,
                domain="",
            )

        # Step 2: Check disposable
        is_disposable = domain in self.DISPOSABLE_DOMAINS
        if is_disposable:
            return VerificationResult(
                email=normalized_email,
                status=EmailStatus.DISPOSABLE,
                confidence=0.95,
                mx_records=[],
                smtp_response=None,
                is_disposable=True,
                is_role_account=False,
                domain=domain,
            )

        # Step 3: Check role account
        local_part = normalized_email.split("@")[0]
        is_role = any(
            local_part.startswith(prefix) or local_part == prefix for prefix in self.ROLE_PREFIXES
        )

        # Step 4: MX record lookup
        mx_records = await self._check_mx(domain)
        if not mx_records:
            return VerificationResult(
                email=normalized_email,
                status=EmailStatus.INVALID,
                confidence=0.8,
                mx_records=[],
                smtp_response=None,
                is_disposable=False,
                is_role_account=is_role,
                domain=domain,
            )

        # Step 5: SMTP verification (optional, can be blocked)
        smtp_status, smtp_response = EmailStatus.UNKNOWN, None
        if self.verify_smtp:
            smtp_status, smtp_response = await self._verify_smtp(normalized_email, mx_records[0])

        # Determine final status
        if smtp_status == EmailStatus.VALID:
            status = EmailStatus.VALID
            confidence = 0.95
        elif is_role:
            status = EmailStatus.CATCH_ALL
            confidence = 0.7
        else:
            status = smtp_status
            confidence = 0.6

        return VerificationResult(
            email=normalized_email,
            status=status,
            confidence=confidence,
            mx_records=mx_records,
            smtp_response=smtp_response,
            is_disposable=False,
            is_role_account=is_role,
            domain=domain,
        )

    async def _check_mx(self, domain: str) -> list:
        """Check MX records for domain."""
        try:
            resolver = dns.resolver.Resolver()
            resolver.timeout = self.timeout
            resolver.lifetime = self.timeout

            answers = await asyncio.to_thread(resolver.resolve, domain, "MX")
            return [str(rdata.exchange).rstrip(".") for rdata in answers]
        except Exception as e:
            logger.debug("MX lookup failed", domain=domain, error=str(e))
            return []

    async def _verify_smtp(self, email: str, mx_host: str) -> tuple[EmailStatus, str | None]:
        """Verify email via SMTP after confirming MX host resolves exclusively to public IPs."""
        from packages.net.ssrf import is_safe_public_host

        if not await asyncio.to_thread(is_safe_public_host, mx_host):
            return EmailStatus.UNKNOWN, f"Blocked unsafe/private MX host: {mx_host}"

        smtp: smtplib.SMTP | None = None
        try:
            smtp = smtplib.SMTP(timeout=self.timeout)
            await asyncio.to_thread(smtp.connect, mx_host, 25)
            await asyncio.to_thread(smtp.helo, "deeptech-outreach.com")
            await asyncio.to_thread(smtp.mail, "verify@deeptech-outreach.com")
            code, message = await asyncio.to_thread(smtp.rcpt, email)
            try:
                await asyncio.to_thread(smtp.quit)
            except Exception:
                pass

            if code == 250:
                return (
                    EmailStatus.VALID,
                    f"250 {message.decode() if isinstance(message, bytes) else message}",
                )
            elif code in [550, 551, 552, 553]:
                return (
                    EmailStatus.INVALID,
                    f"{code} {message.decode() if isinstance(message, bytes) else message}",
                )
            else:
                return (
                    EmailStatus.UNKNOWN,
                    f"{code} {message.decode() if isinstance(message, bytes) else message}",
                )
        except Exception as e:
            logger.debug("SMTP verification failed", email=email, error=str(e))
            return EmailStatus.UNKNOWN, str(e)
        finally:
            if smtp is not None:
                try:
                    await asyncio.to_thread(smtp.close)
                except Exception:
                    pass

    async def batch_verify_async(self, emails: list, max_workers: int = 10) -> list:
        """Verify multiple emails concurrently.

        The coroutine form. Use this from anything already running inside an
        event loop, which includes every Celery task in this codebase.
        """
        semaphore = asyncio.Semaphore(max_workers)

        async def _verify_with_limit(email):
            async with semaphore:
                return await self.verify(email)

        return await asyncio.gather(*[_verify_with_limit(e) for e in emails])

    def batch_verify(self, emails: list, max_workers: int = 10) -> list:
        """Verify multiple emails from synchronous code.

        Raises:
            RuntimeError: If called while an event loop is already running.
                ``asyncio.run`` cannot nest, so the previous behaviour here was
                to fail at runtime inside the Celery task that called it. Use
                :meth:`batch_verify_async` from async contexts instead.
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.batch_verify_async(emails, max_workers))

        raise RuntimeError(
            "batch_verify() cannot run inside an existing event loop. "
            "Await batch_verify_async() instead."
        )
