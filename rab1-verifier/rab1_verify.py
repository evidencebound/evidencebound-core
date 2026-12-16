#!/usr/bin/env python3
"""Independent RAB-1 evidence verifier. Standard library only; no language model."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rab1_verifier.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
