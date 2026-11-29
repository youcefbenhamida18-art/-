"""Adapters that actually drive the external tools.

Every adapter follows the same contract::

    adapter.available() -> bool
    adapter.run(job: dict) -> dict   # {"ok": bool, "backend": str, "outputs": [...]}

If the tool is missing the adapter raises ``NotAvailable`` (imported from
``.errors`` to avoid an import cycle) and the caller in
``studio/pipeline/jobs.py`` falls back to the built-in implementation, recording
the reason in the job log so the UI can show it truthfully.
"""
from __future__ import annotations

from .errors import NotAvailable

__all__ = ["NotAvailable"]
