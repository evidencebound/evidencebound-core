#!/usr/bin/env python3
"""EvidenceBound evidence packages. Standard library only; no language model."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evidence_package.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
