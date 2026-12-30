"""Typed domain exceptions mapped to HTTP responses by global middleware.

Domain and Service layers raise ONLY these framework-agnostic errors — never HTTPException.
"""

from __future__ import annotations

from typing import Any


class DomainError(Exception):
    status_code: int = 400
    error_code: str = "domain_error"

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class NotFoundError(DomainError):
    status_code = 404
    error_code = "not_found"


class UnauthorizedError(DomainError):
    status_code = 401
    error_code = "unauthorized"


class ForbiddenError(DomainError):
    status_code = 403
    error_code = "forbidden"


class ConflictError(DomainError):
    status_code = 409
    error_code = "conflict"


class ValidationError(DomainError):
    status_code = 422
    error_code = "validation_error"


class GuardrailViolationError(DomainError):
    status_code = 422
    error_code = "guardrail_violation"


class BudgetExceededError(DomainError):
    status_code = 429
    error_code = "budget_exceeded"


class ExternalServiceError(DomainError):
    status_code = 502
    error_code = "external_service_error"
