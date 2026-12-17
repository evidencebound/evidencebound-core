#!/usr/bin/env python3
"""EvidenceBound report generator. Standard library only; no language model."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from report_generator.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
