"""Sidebar groups. The studio links to no other product, so the list of products is empty."""

from __future__ import annotations

from dataclasses import dataclass

GROUP_ORDER: tuple[str, ...] = ("Content", "Operations")


@dataclass(frozen=True, slots=True)
class RegistryEntry:
    """A product with an entry of its own in the sidebar."""

    key: str
    label: str
    group: str
    min_role: str = "admin"


REGISTRY: tuple[RegistryEntry, ...] = ()


def declared_env_names() -> frozenset[str]:
    return frozenset()


def secret_env_names() -> frozenset[str]:
    return frozenset()
