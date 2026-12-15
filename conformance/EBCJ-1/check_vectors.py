"""Standalone EBCJ-1 corpus checker (Python standard library only).

This script is an independent second implementation of EBCJ-1. It does not
import ``evidencebound``; it re-implements the rules in ``README.md`` by hand
(string escaping, key ordering, integer rendering, domain-separated SHA-256)
and checks every file in this directory against them:

* ``vectors.json`` and ``vectors-edge.json``: the canonical UTF-8 text, the
  hex bytes and every domain digest must match exactly;
* ``invalid-json.json``: every JSON text must be rejected, either by the strict
  parser (``stage: parse``) or by the EBCJ-1 value-domain check
  (``stage: canonicalize``).

A runtime in another language can port this file directly. Run it as::

    python conformance/EBCJ-1/check_vectors.py

It prints ``EBCJ1_VECTORS_PASS`` and exits 0 on success, or lists every
failure and exits 1.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
VERSION = "EBCJ-1"
VECTOR_FILES = ("vectors.json", "vectors-edge.json")
INVALID_FILE = "invalid-json.json"

# Short escapes used by EBCJ-1 for these code points; every other code point
# below U+0020 is written as \u00XX with lowercase hex. Nothing else is escaped:
# U+007F, U+0085, U+2028, U+2029, U+FEFF, "/" and all non-ASCII are emitted raw.
_SHORT_ESCAPES = {
    0x22: '\\"',
    0x5C: "\\\\",
    0x08: "\\b",
    0x0C: "\\f",
    0x0A: "\\n",
    0x0D: "\\r",
    0x09: "\\t",
}


class Rejected(Exception):
    """A value or JSON text that is outside EBCJ-1."""

    def __init__(self, stage: str, reason: str) -> None:
        super().__init__(f"{stage}: {reason}")
        self.stage = stage
        self.reason = reason


def _string(text: str) -> str:
    out = ['"']
    for char in text:
        code = ord(char)
        if 0xD800 <= code <= 0xDFFF:
            raise Rejected("canonicalize", "lone-surrogate")
        if code in _SHORT_ESCAPES:
            out.append(_SHORT_ESCAPES[code])
        elif code < 0x20:
            out.append(f"\\u{code:04x}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def canonical_text(value: Any) -> str:
    """Independent EBCJ-1 serializer for values produced by ``strict_loads``."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (float, NonIntegerNumber)):
        raise Rejected("canonicalize", "non-integer-number")
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, list):
        return "[" + ",".join(canonical_text(item) for item in value) + "]"
    if isinstance(value, dict):
        # Keys are ordered by Unicode code point. For valid (surrogate-free)
        # strings this equals UTF-8 byte order; it is NOT UTF-16 order.
        for key in value:
            _string(key)
        parts = [f"{_string(key)}:{canonical_text(value[key])}" for key in sorted(value)]
        return "{" + ",".join(parts) + "}"
    raise Rejected("canonicalize", f"unsupported-type:{type(value).__name__}")


def canonical_bytes(value: Any) -> bytes:
    return canonical_text(value).encode("utf-8")


def domain_digest(value: Any, domain: str) -> str:
    prefix = f"evidencebound:{domain}:{VERSION}\0".encode()
    return hashlib.sha256(prefix + canonical_bytes(value)).hexdigest()


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, item in pairs:
        if key in result:
            raise Rejected("parse", "duplicate-key")
        result[key] = item
    return result


def _reject_constant(name: str) -> Any:
    raise Rejected("parse", "non-json-constant")


class NonIntegerNumber:
    """A JSON number with a fraction or exponent, kept verbatim and never rounded.

    Such numbers are outside EBCJ-1 even when their value is integral
    (``1.0``, ``1e2``), so the serializer rejects them.
    """

    def __init__(self, text: str) -> None:
        self.text = text


def strict_loads(text: str) -> Any:
    """Parse JSON text, rejecting duplicate keys and NaN/Infinity tokens."""
    try:
        return json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
            parse_float=NonIntegerNumber,
        )
    except Rejected:
        raise
    except ValueError as exc:
        raise Rejected("parse", "invalid-json") from exc


def check_vectors(path: Path) -> list[str]:
    failures: list[str] = []
    corpus = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicate_keys)
    name = path.name
    if corpus.get("canonicalization_version") != VERSION:
        failures.append(f"{name}: canonicalization_version is not {VERSION}")
    if corpus.get("digest_algorithm") != "SHA-256":
        failures.append(f"{name}: digest_algorithm is not SHA-256")
    domains = corpus.get("domains", [])
    if not domains:
        failures.append(f"{name}: no domains")
    seen: set[str] = set()
    for vector in corpus.get("vectors", []):
        vid = vector.get("id", "<missing id>")
        if vid in seen:
            failures.append(f"{name}:{vid}: duplicate id")
        seen.add(vid)
        try:
            encoded = canonical_bytes(vector["value"])
        except Rejected as exc:
            failures.append(f"{name}:{vid}: value rejected ({exc})")
            continue
        if encoded.decode("utf-8") != vector["canonical_utf8"]:
            failures.append(f"{name}:{vid}: canonical_utf8 mismatch")
        if encoded.hex() != vector["canonical_hex"]:
            failures.append(f"{name}:{vid}: canonical_hex mismatch")
        if bytes.fromhex(vector["canonical_hex"]).decode("utf-8") != vector["canonical_utf8"]:
            failures.append(f"{name}:{vid}: canonical_hex and canonical_utf8 disagree")
        # The canonical text must itself parse back to the same value.
        if canonical_bytes(strict_loads(vector["canonical_utf8"])) != encoded:
            failures.append(f"{name}:{vid}: canonical text does not round-trip")
        if set(vector["digests"]) != set(domains):
            failures.append(f"{name}:{vid}: digest domains differ from corpus domains")
        for domain in domains:
            if domain_digest(vector["value"], domain) != vector["digests"].get(domain):
                failures.append(f"{name}:{vid}: {domain} digest mismatch")
    if not seen:
        failures.append(f"{name}: no vectors")
    return failures


def check_invalid(path: Path) -> list[str]:
    failures: list[str] = []
    corpus = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicate_keys)
    seen: set[str] = set()
    for case in corpus.get("cases", []):
        cid = case.get("id", "<missing id>")
        if cid in seen:
            failures.append(f"{path.name}:{cid}: duplicate id")
        seen.add(cid)
        try:
            canonical_bytes(strict_loads(case["json_text"]))
        except Rejected as exc:
            where = f"{path.name}:{cid}"
            if exc.stage != case["stage"]:
                failures.append(f"{where}: rejected at {exc.stage}, expected {case['stage']}")
            elif exc.reason != case["reason"]:
                failures.append(f"{where}: reason {exc.reason}, expected {case['reason']}")
            continue
        failures.append(f"{path.name}:{cid}: accepted, but must be rejected")
    if not seen:
        failures.append(f"{path.name}: no cases")
    return failures


def main() -> int:
    failures: list[str] = []
    for name in VECTOR_FILES:
        failures.extend(check_vectors(HERE / name))
    failures.extend(check_invalid(HERE / INVALID_FILE))
    if failures:
        for failure in failures:
            print(f"FAIL {failure}")
        print("EBCJ1_VECTORS_FAIL")
        return 1
    print("EBCJ1_VECTORS_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
