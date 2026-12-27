"""Composable, deterministic AI output guardrails (Open/Closed Principle).

Every rule implements GuardrailRule and evaluates drafted text without DB or LLM calls.
"""

from __future__ import annotations

import re
from typing import Protocol

from packages.contracts.outreach import GuardrailIssueDTO

_UNTRUE_PATTERNS = re.compile(
    r"\b(our (?:existing |current |many )?(?:customers|clients)|"
    r"we(?: have|'ve)? (?:already )?(?:painted|completed|delivered|deployed|served|worked with)|"
    r"cost savings?|industry[- ]leading|best[- ]in[- ]class|risk[- ]free|"
    r"as (?:we )?discussed|as promised|referred by|limited[- ]time|act now)\b",
    re.I,
)
_PLACEHOLDER_PATTERN = re.compile(r"\{\{[^}]+\}\}|\[[A-Z][^\]]{1,40}\]|<[A-Z][^>]{1,30}>")
_RAW_LINK_PATTERN = re.compile(r"https?://\S+|www\.\S+", re.I)


class TextGuardrailRule(Protocol):
    name: str

    def evaluate(self, text: str, *, verified_claims: list[str]) -> list[GuardrailIssueDTO]: ...


class UntrueClaimRule:
    name = "untrue_claims"

    def evaluate(self, text: str, *, verified_claims: list[str]) -> list[GuardrailIssueDTO]:
        matches = _UNTRUE_PATTERNS.findall(text)
        if not matches:
            return []
        verified_lower = " ".join(verified_claims).lower()
        issues: list[GuardrailIssueDTO] = []
        for m in set(matches):
            if m.lower() not in verified_lower:
                issues.append(
                    GuardrailIssueDTO(
                        rule=self.name,
                        severity="block",
                        detail=f"Unverified or exaggerated claim detected: '{m}'",
                    )
                )
        return issues


class PlaceholderLeakRule:
    name = "placeholder_leak"

    def evaluate(self, text: str, *, verified_claims: list[str]) -> list[GuardrailIssueDTO]:
        found = _PLACEHOLDER_PATTERN.findall(text)
        if not found:
            return []
        return [
            GuardrailIssueDTO(
                rule=self.name,
                severity="block",
                detail=f"Unresolved template placeholder(s) found: {', '.join(found[:3])}",
            )
        ]


class UnverifiedLinkRule:
    name = "unverified_link"

    def evaluate(self, text: str, *, verified_claims: list[str]) -> list[GuardrailIssueDTO]:
        links = _RAW_LINK_PATTERN.findall(text)
        if not links:
            return []
        allowed = " ".join(verified_claims)
        bad = [lnk for lnk in links if lnk not in allowed]
        if not bad:
            return []
        return [
            GuardrailIssueDTO(
                rule=self.name,
                severity="block",
                detail=f"Fabricated or unverified link(s) in draft: {', '.join(bad[:2])}",
            )
        ]


class OutreachOutputGuardrails:
    """Runs an extensible sequence of deterministic rules on generated outreach text."""

    def __init__(self, rules: list[TextGuardrailRule] | None = None) -> None:
        self._rules: list[TextGuardrailRule] = rules or [
            UntrueClaimRule(),
            PlaceholderLeakRule(),
            UnverifiedLinkRule(),
        ]

    def check(self, text: str, *, verified_claims: list[str] | None = None) -> list[GuardrailIssueDTO]:
        claims = verified_claims or []
        issues: list[GuardrailIssueDTO] = []
        for rule in self._rules:
            issues.extend(rule.evaluate(text, verified_claims=claims))
        return issues

    @staticmethod
    def is_passing(issues: list[GuardrailIssueDTO]) -> bool:
        return not any(i.severity == "block" for i in issues)
