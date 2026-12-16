import ast
import functools
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidencebound import (
    ActionDecision,
    CanonicalizationError,
    Checkpoint,
    DependencyGraph,
    EvidenceRecord,
    EvidenceState,
    PolicyBinding,
    ProvenanceRecord,
    canonical_bytes,
    digest,
    verify_checkpoint,
    verify_receipt,
)

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "conformance" / "EBCJ-1" / "vectors.json"
INVALID = ROOT / "conformance" / "EBCJ-1" / "invalid-python.json"
EBCJ1_DIR = ROOT / "conformance" / "EBCJ-1"
EDGE_CORPUS = EBCJ1_DIR / "vectors-edge.json"
INVALID_JSON = EBCJ1_DIR / "invalid-json.json"
CHECKER = EBCJ1_DIR / "check_vectors.py"
# Content pin of the original 10-vector corpus (SHA-256 of its EBCJ-1 bytes).
# Existing EBCJ-1 vectors must never change; new cases go in vectors-edge.json.
ORIGINAL_CORPUS_PIN = "1d97cb57447aefa0b0122902634dfd8928d4ba9b6b36eb402baa9c8cbbca5cda"
PROPERTY_SETTINGS = settings(max_examples=80, deadline=None, derandomize=True)
TEXT = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=16)
SCALAR = st.one_of(st.none(), st.booleans(), st.integers(-10**12, 10**12), TEXT)
JSON_VALUE = st.recursive(
    SCALAR,
    lambda children: st.one_of(
        st.lists(children, max_size=5),
        st.dictionaries(TEXT, children, max_size=5),
    ),
    max_leaves=20,
)


def make_checkpoint(
    checkpoint_id: str,
    *,
    output: object,
    depends_on: tuple[str, ...] = (),
    evidence_value: object | None = None,
) -> Checkpoint:
    payload = {"value": checkpoint_id if evidence_value is None else evidence_value}
    evidence = EvidenceRecord(
        f"e-{checkpoint_id}",
        payload,
        ProvenanceRecord("conformance", f"urn:evidencebound:{checkpoint_id}"),
    )
    return Checkpoint(
        checkpoint_id,
        "property-agent",
        (evidence,),
        output,
        PolicyBinding("property-policy", "1"),
        depends_on=depends_on,
    )


def test_fixed_ebcj1_conformance_vectors_match_production_implementation():
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert corpus["canonicalization_version"] == "EBCJ-1"
    assert corpus["digest_algorithm"] == "SHA-256"
    ids = [vector["id"] for vector in corpus["vectors"]]
    assert len(ids) == len(set(ids))

    for vector in corpus["vectors"]:
        encoded = canonical_bytes(vector["value"])
        assert encoded.decode("utf-8") == vector["canonical_utf8"]
        assert encoded.hex() == vector["canonical_hex"]
        for domain in corpus["domains"]:
            assert digest(vector["value"], domain=domain) == vector["digests"][domain]

    by_id = {vector["id"]: vector for vector in corpus["vectors"]}
    assert by_id["unicode-composed"]["canonical_hex"] != by_id["unicode-decomposed"][
        "canonical_hex"
    ]


def test_python_invalid_input_corpus_fails_closed():
    invalid = json.loads(INVALID.read_text(encoding="utf-8"))
    values = {
        "float": 1.5,
        "nested-float": {"x": [1.5]},
        "bytes": b"raw",
        "non-string-key": {1: "value"},
    }
    assert {case["id"] for case in invalid["cases"]} == set(values)
    for case in invalid["cases"]:
        assert case["expected_exception"] == "CanonicalizationError"
        with pytest.raises(
            CanonicalizationError,
            match=re.escape(case["reason_contains"]),
        ):
            canonical_bytes(values[case["id"]])


@functools.cache
def _load_checker():
    spec = importlib.util.spec_from_file_location("ebcj1_check_vectors", CHECKER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_original_ebcj1_vectors_are_unchanged():
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert len(corpus["vectors"]) == 10
    assert hashlib.sha256(canonical_bytes(corpus)).hexdigest() == ORIGINAL_CORPUS_PIN


def test_edge_ebcj1_vectors_match_production_implementation():
    corpus = json.loads(EDGE_CORPUS.read_text(encoding="ascii"))
    original = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert corpus["canonicalization_version"] == "EBCJ-1"
    assert corpus["digest_algorithm"] == "SHA-256"
    assert corpus["domains"] == original["domains"]
    ids = [vector["id"] for vector in corpus["vectors"]]
    assert len(ids) == len(set(ids))
    assert not set(ids) & {vector["id"] for vector in original["vectors"]}

    for vector in corpus["vectors"]:
        encoded = canonical_bytes(vector["value"])
        assert encoded.decode("utf-8") == vector["canonical_utf8"], vector["id"]
        assert encoded.hex() == vector["canonical_hex"], vector["id"]
        for domain in corpus["domains"]:
            assert digest(vector["value"], domain=domain) == vector["digests"][domain]

    by_id = {vector["id"]: vector for vector in corpus["vectors"]}
    # Code-point key order, not UTF-16 order (RFC 8785/JCS would reverse these).
    assert by_id["key-order-codepoint-not-utf16"]["canonical_utf8"].index(
        "｡"
    ) < by_id["key-order-codepoint-not-utf16"]["canonical_utf8"].index("\U0001f600")
    # No escaping beyond the C0 controls, quote and backslash.
    for raw in (" ", " ", "\x7f", "﻿", "/"):
        assert any(raw in vector["canonical_utf8"] for vector in corpus["vectors"])
    assert not by_id["bom-raw"]["canonical_hex"].startswith("efbbbf")
    # Integers beyond IEEE-754 double precision are emitted exactly.
    assert by_id["int-2p53-plus-1"]["canonical_utf8"] == "9007199254740993"


# What the Python reference stack does with each language-neutral invalid JSON text
# when an integrator decodes it with stdlib ``json.loads`` (default options) and
# passes the result to ``canonical_bytes``. PINNED observations, not requirements:
# * duplicate keys are not detected: stdlib ``json`` keeps the last value, so the
#   integrator's parser, not EBCJ-1 canonicalization, must reject them;
# * NaN/Infinity are accepted by stdlib ``json`` but then fail as floats;
# * lone surrogates fail with ``UnicodeEncodeError`` from UTF-8 encoding, not with
#   ``CanonicalizationError``. Both are ``ValueError`` subclasses, so the call still
#   fails closed, but a caller catching only ``CanonicalizationError`` will not
#   catch it.
PYTHON_STDLIB_OUTCOME = {
    "duplicate-key": "accepted-last-wins",
    "duplicate-key-same-value": "accepted-last-wins",
    "nan": "CanonicalizationError",
    "infinity": "CanonicalizationError",
    "negative-infinity": "CanonicalizationError",
    "trailing-comma": "JSONDecodeError",
    "leading-zero": "JSONDecodeError",
    "single-quotes": "JSONDecodeError",
    "unterminated-string": "JSONDecodeError",
    "raw-control-in-string": "JSONDecodeError",
    "fraction": "CanonicalizationError",
    "integral-fraction": "CanonicalizationError",
    "exponent": "CanonicalizationError",
    "negative-zero-fraction": "CanonicalizationError",
    "zero-exponent": "CanonicalizationError",
    "overflow-exponent": "CanonicalizationError",
    "nested-fraction": "CanonicalizationError",
    "lone-high-surrogate": "UnicodeEncodeError",
    "lone-low-surrogate": "UnicodeEncodeError",
    "reversed-surrogate-pair": "UnicodeEncodeError",
    "surrogate-in-key": "UnicodeEncodeError",
}


def test_invalid_json_corpus_python_reference_outcomes_are_pinned():
    invalid = json.loads(INVALID_JSON.read_text(encoding="ascii"))
    assert invalid["canonicalization_version"] == "EBCJ-1"
    cases = {case["id"]: case for case in invalid["cases"]}
    assert len(cases) == len(invalid["cases"])
    assert set(cases) == set(PYTHON_STDLIB_OUTCOME)

    for case_id, case in cases.items():
        assert case["stage"] in invalid["stages"]
        expected = PYTHON_STDLIB_OUTCOME[case_id]
        try:
            value = json.loads(case["json_text"])
        except json.JSONDecodeError:
            assert expected == "JSONDecodeError", case_id
            assert case["stage"] == "parse", case_id
            continue
        try:
            canonical_bytes(value)
        except CanonicalizationError:
            assert expected == "CanonicalizationError", case_id
            continue
        except UnicodeEncodeError:
            assert expected == "UnicodeEncodeError", case_id
            assert case["reason"] == "lone-surrogate", case_id
            continue
        assert expected == "accepted-last-wins", case_id
        assert case["reason"] == "duplicate-key", case_id


def test_every_canonicalize_stage_case_fails_closed_in_production():
    invalid = json.loads(INVALID_JSON.read_text(encoding="ascii"))
    for case in invalid["cases"]:
        if case["stage"] != "canonicalize":
            continue
        with pytest.raises(ValueError):
            canonical_bytes(json.loads(case["json_text"]))


def test_standalone_checker_imports_only_the_standard_library():
    tree = ast.parse(CHECKER.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            imported.add((node.module or "").split(".")[0])
    assert imported <= {"__future__", "hashlib", "json", "sys", "pathlib", "typing"}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert not names & {"__import__", "exec", "eval"}


def _run_checker(directory: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(directory / "check_vectors.py")],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_standalone_checker_passes_from_outside_the_repository(tmp_path):
    result = _run_checker(EBCJ1_DIR, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "EBCJ1_VECTORS_PASS"


@pytest.mark.parametrize(
    "mutation",
    [
        "original-digest",
        "edge-hex",
        "edge-utf8",
        "edge-key-order",
        "invalid-accepted",
        "invalid-wrong-stage",
    ],
)
def test_standalone_checker_detects_corpus_corruption(tmp_path, mutation):
    copy = tmp_path / "EBCJ-1"
    shutil.copytree(EBCJ1_DIR, copy, ignore=shutil.ignore_patterns("__pycache__"))
    if mutation == "original-digest":
        path = copy / "vectors.json"
        corpus = json.loads(path.read_text(encoding="utf-8"))
        old = corpus["vectors"][0]["digests"]["evidence"]
        corpus["vectors"][0]["digests"]["evidence"] = ("0" if old[0] != "0" else "1") + old[1:]
    elif mutation.startswith("edge"):
        path = copy / "vectors-edge.json"
        corpus = json.loads(path.read_text(encoding="ascii"))
        by_id = {vector["id"]: vector for vector in corpus["vectors"]}
        if mutation == "edge-hex":
            vector = by_id["int-2p53-plus-1"]
            vector["canonical_hex"] = vector["canonical_hex"][:-2] + "32"
        elif mutation == "edge-utf8":
            by_id["line-separators-raw"]["canonical_utf8"] = '"a\\u2028b\\u2029c"'
        else:
            vector = by_id["key-order-codepoint-not-utf16"]
            reordered = '{"\U0001f600":2,"｡":1}'
            vector["canonical_utf8"] = reordered
            vector["canonical_hex"] = reordered.encode("utf-8").hex()
    else:
        path = copy / "invalid-json.json"
        corpus = json.loads(path.read_text(encoding="ascii"))
        if mutation == "invalid-accepted":
            corpus["cases"][0]["json_text"] = '{"a":1}'
        else:
            corpus["cases"][-1]["stage"] = "parse"
    path.write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")

    result = _run_checker(copy, tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL " in result.stdout
    assert result.stdout.strip().endswith("EBCJ1_VECTORS_FAIL")


@PROPERTY_SETTINGS
@given(JSON_VALUE)
def test_independent_checker_implementation_agrees_with_production(value):
    checker = _load_checker()
    assert checker.canonical_bytes(value) == canonical_bytes(value)
    for domain in ("evidence", "checkpoint", "operation", "verification"):
        assert checker.domain_digest(value, domain) == digest(value, domain=domain)


@PROPERTY_SETTINGS
@given(JSON_VALUE)
def test_production_canonical_text_parses_strictly(value):
    checker = _load_checker()
    encoded = canonical_bytes(value).decode("utf-8")
    assert checker.canonical_bytes(checker.strict_loads(encoded)) == canonical_bytes(value)


@PROPERTY_SETTINGS
@given(JSON_VALUE)
def test_supported_values_round_trip_to_same_canonical_bytes(value):
    encoded = canonical_bytes(value)
    decoded = json.loads(encoded.decode("utf-8"))
    assert canonical_bytes(decoded) == encoded


@PROPERTY_SETTINGS
@given(st.dictionaries(TEXT, JSON_VALUE, max_size=8))
def test_mapping_insertion_order_does_not_change_canonical_bytes(mapping):
    reversed_mapping = dict(reversed(list(mapping.items())))
    assert canonical_bytes(mapping) == canonical_bytes(reversed_mapping)


@PROPERTY_SETTINGS
@given(
    JSON_VALUE,
    st.sampled_from(
        [
            ("evidence", "checkpoint"),
            ("checkpoint", "verification"),
            ("verification", "operation"),
            ("operation", "evidence"),
        ]
    ),
)
def test_digest_domains_are_separated_for_same_payload(value, domains):
    left, right = domains
    assert left != right
    assert digest(value, domain=left) != digest(value, domain=right)


@PROPERTY_SETTINGS
@given(st.integers(-10**9, 10**9), st.integers(1, 10**6))
def test_changed_evidence_is_review_required_not_refuted(original, delta):
    checkpoint = make_checkpoint("changed", output={"answer": 1}, evidence_value=original)
    current = EvidenceRecord(
        "e-changed",
        {"value": original + delta},
        ProvenanceRecord("conformance", "urn:evidencebound:changed"),
    )
    result = verify_checkpoint(checkpoint, current_evidence={"e-changed": current})

    assert result.evidence[0].state is EvidenceState.CHANGED
    assert all(item.state is not EvidenceState.REFUTED for item in result.evidence)
    assert result.action is ActionDecision.REVIEW_REQUIRED


@PROPERTY_SETTINGS
@given(st.integers(-10**9, 10**9), st.integers(1, 10**6))
def test_protected_checkpoint_mutation_breaks_retained_receipt(value, delta):
    checkpoint = make_checkpoint("receipt", output={"value": value})
    result = verify_checkpoint(checkpoint)
    mutated = replace(checkpoint, output={"value": value + delta})

    assert verify_receipt(result.receipt, checkpoint)
    assert not verify_receipt(result.receipt, mutated)
    rechecked = verify_checkpoint(mutated, prior_receipt=result.receipt)
    assert rechecked.action is ActionDecision.BLOCK


@st.composite
def dag_cases(draw):
    node_count = draw(st.integers(min_value=1, max_value=8))
    pairs = [(child, parent) for child in range(1, node_count) for parent in range(child)]
    flags = draw(st.lists(st.booleans(), min_size=len(pairs), max_size=len(pairs)))
    dependencies = {index: [] for index in range(node_count)}
    for (child, parent), enabled in zip(pairs, flags, strict=True):
        if enabled:
            dependencies[child].append(parent)
    roots = draw(
        st.sets(
            st.integers(min_value=0, max_value=node_count - 1),
            min_size=1,
            max_size=node_count,
        )
    )
    checkpoints = tuple(
        make_checkpoint(
            f"n{index}",
            output={"node": index},
            depends_on=tuple(f"n{parent}" for parent in dependencies[index]),
        )
        for index in range(node_count)
    )
    return checkpoints, dependencies, roots


@PROPERTY_SETTINGS
@given(dag_cases())
def test_generated_dag_blast_radius_is_exact(case):
    checkpoints, dependencies, roots = case
    graph = DependencyGraph(checkpoints)
    children = {index: set() for index in dependencies}
    for child, parents in dependencies.items():
        for parent in parents:
            children[parent].add(child)

    expected = set(roots)
    pending = list(roots)
    while pending:
        current = pending.pop()
        for child in children[current]:
            if child not in expected:
                expected.add(child)
                pending.append(child)

    expected_ids = {f"n{index}" for index in expected}
    root_ids = tuple(f"n{index}" for index in roots)
    expected_order = tuple(
        checkpoint_id
        for checkpoint_id in graph.topological_order()
        if checkpoint_id in expected_ids
    )
    assert graph.blast_radius(root_ids) == expected_order
    assert set(graph.blast_radius(root_ids)) == expected_ids


# ---------------------------------------------------------------------------
# E3 (night T22, refs #80): integers past CPython's int-to-str digit limit.
#
# EBCJ-1 (SPEC §1) admits "integer" with no range. CPython 3.11+ refuses to convert an
# int with more than ``sys.get_int_max_str_digits()`` decimal digits (default 4300) to
# text. The pins below record current behaviour, semantics unchanged
# (``docs/findings/README.md`` row E3):
#
# * ``canonical_bytes`` raises a plain ``ValueError``, not ``CanonicalizationError``;
# * ``verify_checkpoint`` / ``verify_receipt`` raise the same error and return nothing;
# * ``SQLiteStore.commit_bundle`` / ``apply_operation`` raise before ``BEGIN``: no row;
# * the accepted range depends on interpreter configuration. A bundle written with the
#   limit off fails closed (``PersistenceIntegrityError``) when reopened under the default.
# ---------------------------------------------------------------------------

DEFAULT_INT_DIGITS = 4300
LIMIT_MESSAGE = "Exceeds the limit"
OVER_LIMIT = (10**DEFAULT_INT_DIGITS, -(10**DEFAULT_INT_DIGITS), 7 * 10**5000)
AT_LIMIT = (10**DEFAULT_INT_DIGITS - 1, -(10**DEFAULT_INT_DIGITS - 1))


@pytest.fixture
def default_int_digits():
    # Pin the CPython default so PYTHONINTMAXSTRDIGITS / -X int_max_str_digits cannot
    # change what these tests observe; restore whatever the session had.
    previous = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(DEFAULT_INT_DIGITS)
    try:
        yield DEFAULT_INT_DIGITS
    finally:
        sys.set_int_max_str_digits(previous)


def _assert_plain_limit_error(excinfo):
    assert type(excinfo.value) is ValueError
    assert not isinstance(excinfo.value, CanonicalizationError)
    assert LIMIT_MESSAGE in str(excinfo.value)


@pytest.mark.parametrize("value", OVER_LIMIT, ids=["10^4300", "-10^4300", "7e5000"])
@pytest.mark.parametrize(
    "wrap",
    [lambda v: v, lambda v: [v], lambda v: {"k": {"n": [None, v]}}],
    ids=["bare", "in-array", "nested"],
)
def test_pinned_e3_over_limit_int_raises_plain_value_error(default_int_digits, value, wrap):
    with pytest.raises(ValueError) as excinfo:
        canonical_bytes(wrap(value))
    _assert_plain_limit_error(excinfo)
    with pytest.raises(ValueError) as excinfo:
        digest(wrap(value), domain="checkpoint")
    _assert_plain_limit_error(excinfo)


@pytest.mark.parametrize("value", AT_LIMIT, ids=["10^4300-1", "-(10^4300-1)"])
def test_e3_int_at_the_digit_limit_is_canonicalized_exactly(default_int_digits, value):
    # The sign does not count toward the limit; 4300 digits are emitted unrounded.
    assert canonical_bytes(value) == str(value).encode("ascii")
    assert len(str(abs(value))) == DEFAULT_INT_DIGITS
    assert json.loads(canonical_bytes([value])) == [value]


def _e3_verify_calls():
    big = 10**DEFAULT_INT_DIGITS
    honest = make_checkpoint("c-e3", output={"o": 1})
    big_output = make_checkpoint("c-e3", output={"o": big})
    big_snapshot = make_checkpoint("c-e3", output={"o": 1}, evidence_value=big)
    current_big = EvidenceRecord(
        "e-c-e3", {"value": big}, ProvenanceRecord("conformance", "urn:evidencebound:c-e3")
    )
    new_big = replace(current_big, evidence_id="e-new")
    receipt = verify_checkpoint(honest).receipt
    return {
        "output": lambda: verify_checkpoint(big_output),
        "snapshot-evidence": lambda: verify_checkpoint(big_snapshot),
        "current-evidence": lambda: verify_checkpoint(
            honest, current_evidence={"e-c-e3": current_big}
        ),
        "new-current-evidence": lambda: verify_checkpoint(
            honest, current_evidence={"e-c-e3": honest.evidence[0], "e-new": new_big}
        ),
        "verify_receipt": lambda: verify_receipt(receipt, big_output),
    }


@pytest.mark.parametrize(
    "case",
    ["current-evidence", "new-current-evidence", "output", "snapshot-evidence", "verify_receipt"],
)
def test_pinned_e3_verification_raises_and_never_returns(default_int_digits, case):
    calls = _e3_verify_calls()
    assert len(calls) == 5
    with pytest.raises(ValueError) as excinfo:
        calls[case]()
    _assert_plain_limit_error(excinfo)


E3_TABLES = ("eb_checkpoints", "eb_receipts", "eb_verifications", "eb_replay")


def _row_counts(store):
    connection = store._connection
    return {
        table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in E3_TABLES
    }


def test_pinned_e3_sqlite_store_writes_nothing_for_over_limit_ints(default_int_digits, tmp_path):
    from evidencebound.providers.sqlite import SQLiteStore

    big = 10**DEFAULT_INT_DIGITS
    honest = make_checkpoint("c-e3", output={"o": 1})
    honest_op = replace(honest, operation_id="op-e3")
    store = SQLiteStore(tmp_path / "e3.db")
    try:
        empty = _row_counts(store)
        assert set(empty.values()) == {0}
        calls = [
            # Over-limit checkpoint, with an honest result for a different payload.
            lambda: store.commit_bundle(
                make_checkpoint("c-e3", output={"o": big}), verify_checkpoint(honest)
            ),
            # Honest bundle, over-limit replay payload.
            lambda: store.commit_bundle(
                honest_op,
                verify_checkpoint(honest_op),
                operation_id="op-e3",
                operation_payload={"n": big},
            ),
            lambda: store.apply_operation("op-plain", [big]),
        ]
        for call in calls:
            with pytest.raises(ValueError) as excinfo:
                call()
            _assert_plain_limit_error(excinfo)
            assert not store._connection.in_transaction
            assert _row_counts(store) == empty
        # The store is still usable, and the same operation IDs are still free.
        status = store.commit_bundle(
            honest_op, verify_checkpoint(honest_op), operation_id="op-e3", operation_payload={}
        )
        assert status is not None and status.value == "APPLIED"
        assert store.apply_operation("op-plain", [1]).value == "APPLIED"
    finally:
        store.close()


def test_pinned_e3_limit_is_interpreter_config_and_reload_fails_closed(
    default_int_digits, tmp_path
):
    from evidencebound.persistence import PersistenceIntegrityError
    from evidencebound.providers.sqlite import SQLiteStore

    big_checkpoint = make_checkpoint("c-e3", output={"o": 10**DEFAULT_INT_DIGITS})
    path = tmp_path / "e3-unlimited.db"
    sys.set_int_max_str_digits(0)  # back to 4300 below, and the fixture restores the session
    result = verify_checkpoint(big_checkpoint)
    assert result.action is ActionDecision.ALLOW
    assert verify_receipt(result.receipt, big_checkpoint)
    writer = SQLiteStore(path)
    try:
        writer.commit_bundle(big_checkpoint, result)
    finally:
        writer.close()

    sys.set_int_max_str_digits(DEFAULT_INT_DIGITS)
    with pytest.raises(ValueError) as excinfo:
        verify_receipt(result.receipt, big_checkpoint)
    _assert_plain_limit_error(excinfo)
    reader = SQLiteStore(path)
    try:
        for load in (
            lambda: reader.load_checkpoint("c-e3"),
            lambda: reader.load_verification("c-e3"),
            reader.load_graph,
            reader.load_recovery_state,
        ):
            with pytest.raises(PersistenceIntegrityError, match="malformed canonical JSON"):
                load()
    finally:
        reader.close()
