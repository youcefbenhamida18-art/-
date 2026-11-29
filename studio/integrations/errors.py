"""Shared error type for integration adapters (imported before submodules)."""
from __future__ import annotations


class NotAvailable(RuntimeError):
    def __init__(self, slug: str, detail: str = "") -> None:
        self.slug = slug
        self.detail = detail
        super().__init__(f"integration '{slug}' is not available. {detail}".strip())
