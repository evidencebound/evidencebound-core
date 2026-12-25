"""EBCJ-1 second runtime: the dependency-free Node.js checker.

``conformance/EBCJ-1/check_vectors.mjs`` re-implements EBCJ-1 in JavaScript
without ``evidencebound``, Python, npm packages or ``JSON.parse``. These tests
check that it stays independent (static guard, no Node needed), that it passes
the published corpus from outside the repository, that it catches corrupted
corpus copies (including the JavaScript-specific traps: rounded big integers and
UTF-16 key order), and that it agrees with the production implementation on
generated values.

Tests that execute the checker need a ``node`` executable on ``PATH`` and are
skipped without one; the static guard always runs.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidencebound import canonical_bytes, digest

ROOT = Path(__file__).resolve().parents[1]
EBCJ1_DIR = ROOT / "conformance" / "EBCJ-1"
NODE_CHECKER = EBCJ1_DIR / "check_vectors.mjs"
NODE = shutil.which("node")
DOMAINS = ["evidence", "checkpoint", "operation"]
ALLOWED_IMPORTS = {"node:crypto", "node:fs", "node:path", "node:url"}

needs_node = pytest.mark.skipif(NODE is None, reason="node executable not on PATH")

# Characters that separate code-point order from UTF-16 order, controls that
# need escapes, and characters that must stay raw.
TRICKY = st.sampled_from(
    ["a", "B", "\x00", "\x1f", '"', "\\", "/", "\x7f", " ", "﻿", "｡",
     "\U0001f600", "\U00010000", "\U0010ffff", "é", "é"]
)
TEXT = st.lists(
    st.one_of(TRICKY, st.characters(blacklist_categories=("Cs",))), max_size=8
).map("".join)
SCALAR = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),  # unbounded: exercises integers beyond 2^53
    st.integers(-(2**70), 2**70),
    TEXT,
)
JSON_VALUE = st.recursive(
    SCALAR,
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(TEXT, children, max_size=5),
    ),
    max_leaves=16,
)


def test_node_checker_uses_only_node_builtins():
    source = NODE_CHECKER.read_text(encoding="utf-8")
    import_lines = [line for line in source.splitlines() if line.startswith("import")]
    specifiers = set()
    for line in import_lines:
        match = re.fullmatch(r'import \{[\w, ]+\} from "([^"]+)";', line)
        assert match is not None, line
        specifiers.add(match.group(1))
    assert specifiers == ALLOWED_IMPORTS
    code = "\n".join(
        line for line in source.splitlines() if not line.lstrip().startswith("//")
    )
    for forbidden in ("require(", "import(", "eval(", "Function(", "JSON.parse",
                      "child_process", "process.env", "evidencebound."):
        assert forbidden not in code, forbidden


def _run(directory: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    assert NODE is not None
    return subprocess.run(
        [NODE, str(directory / "check_vectors.mjs")],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


def _copy_corpus(tmp_path: Path) -> Path:
    copy = tmp_path / "EBCJ-1"
    shutil.copytree(EBCJ1_DIR, copy, ignore=shutil.ignore_patterns("__pycache__"))
    return copy


@needs_node
def test_node_checker_passes_published_corpus_from_outside_the_repository(tmp_path):
    result = _run(EBCJ1_DIR, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "EBCJ1_VECTORS_PASS"


def _edge_vector(corpus: dict, vector_id: str) -> dict:
    return next(vector for vector in corpus["vectors"] if vector["id"] == vector_id)


def _set_text(vector: dict, text: str) -> None:
    vector["canonical_utf8"] = text
    vector["canonical_hex"] = text.encode("utf-8").hex()


@needs_node
@pytest.mark.parametrize(
    "mutation",
    [
        "original-digest",
        "edge-hex",
        "edge-rounded-big-integer",
        "edge-utf16-key-order",
        "edge-escaped-line-separator",
        "edge-ascii-escaped-non-bmp",
        "invalid-accepted",
        "invalid-wrong-stage",
        "invalid-wrong-reason",
        "invalid-duplicate-key-accepted-last-wins",
    ],
)
def test_node_checker_detects_corpus_corruption(tmp_path, mutation):
    copy = _copy_corpus(tmp_path)
    if mutation == "original-digest":
        path = copy / "vectors.json"
        corpus = json.loads(path.read_text(encoding="utf-8"))
        old = corpus["vectors"][0]["digests"]["evidence"]
        corpus["vectors"][0]["digests"]["evidence"] = ("0" if old[0] != "0" else "1") + old[1:]
    elif mutation.startswith("edge"):
        path = copy / "vectors-edge.json"
        corpus = json.loads(path.read_text(encoding="ascii"))
        if mutation == "edge-hex":
            vector = _edge_vector(corpus, "int-2p53-plus-1")
            vector["canonical_hex"] = vector["canonical_hex"][:-2] + "32"
        elif mutation == "edge-rounded-big-integer":
            # What JSON.parse + JSON.stringify would produce for 2^53+1.
            _set_text(_edge_vector(corpus, "int-2p53-plus-1"), "9007199254740992")
        elif mutation == "edge-utf16-key-order":
            # What Array.prototype.sort() would produce (UTF-16 order, as in JCS).
            _set_text(_edge_vector(corpus, "key-order-codepoint-not-utf16"),
                      '{"\U0001f600":2,"｡":1}')
        elif mutation == "edge-escaped-line-separator":
            # What a JavaScript-safe serializer might emit; EBCJ-1 keeps it raw.
            _set_text(_edge_vector(corpus, "line-separators-raw"), '"a\\u2028b\\u2029c"')
        else:
            vector = _edge_vector(corpus, "non-bmp")
            text = vector["canonical_utf8"]
            assert "\U0001f600" in text
            _set_text(vector, text.replace("\U0001f600", "\\ud83d\\ude00"))
    else:
        path = copy / "invalid-json.json"
        corpus = json.loads(path.read_text(encoding="ascii"))
        by_id = {case["id"]: case for case in corpus["cases"]}
        if mutation == "invalid-accepted":
            corpus["cases"][0]["json_text"] = '{"a":1}'
        elif mutation == "invalid-wrong-stage":
            by_id["lone-high-surrogate"]["stage"] = "parse"
        elif mutation == "invalid-wrong-reason":
            by_id["nan"]["reason"] = "invalid-json"
        else:
            # A duplicate-key case must be rejected, never resolved to the last value.
            by_id["duplicate-key"]["stage"] = "canonicalize"
    path.write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")

    result = _run(copy, tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL " in result.stdout
    assert result.stdout.strip().endswith("EBCJ1_VECTORS_FAIL")


@needs_node
@settings(max_examples=12, deadline=None, derandomize=True)
@given(st.lists(JSON_VALUE, min_size=1, max_size=25))
def test_node_checker_agrees_with_production_on_generated_values(tmp_path_factory, values):
    """Production output becomes a corpus; the Node checker must accept it unchanged."""
    copy = _copy_corpus(tmp_path_factory.mktemp("generated"))
    vectors = []
    for index, value in enumerate(values):
        encoded = canonical_bytes(value)
        vectors.append(
            {
                "id": f"generated-{index}",
                "value": value,
                "canonical_utf8": encoded.decode("utf-8"),
                "canonical_hex": encoded.hex(),
                "digests": {domain: digest(value, domain=domain) for domain in DOMAINS},
            }
        )
    corpus = {
        "canonicalization_version": "EBCJ-1",
        "digest_algorithm": "SHA-256",
        "domains": DOMAINS,
        "vectors": vectors,
    }
    # ensure_ascii=True: every non-ASCII character goes through the \u parser path.
    (copy / "vectors.json").write_text(json.dumps(corpus), encoding="utf-8")

    result = _run(copy, copy.parent)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "EBCJ1_VECTORS_PASS"
