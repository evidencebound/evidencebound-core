"""Clean-room external consumer of evidencebound-core.

This package is a maintainer-authored fixture. It deliberately imports only
names exported by ``evidencebound.__all__`` and the documented
``evidencebound.providers.sqlite.SQLiteStore`` provider, and it owns its own
thin adapter instead of reusing ``evidencebound.adapters``. It is evidence that
the public surface is sufficient for an outside integration; it is not
evidence of independent adoption.
"""
from __future__ import annotations

__all__ = ["adapter", "scenario"]
