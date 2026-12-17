from __future__ import annotations

from typing import Any


class ReportError(Exception):
    """The report cannot be produced. ``findings`` holds redaction-scan results, if any."""

    def __init__(self, message: str, findings: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.findings: list[dict[str, Any]] = findings or []
