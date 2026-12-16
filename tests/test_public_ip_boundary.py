"""Contract for ``tools/validate_public_ip_boundary.py`` (night task T30, refs #80).

The gate scans every tracked file of the real repository, including this one.
Every credential-shaped string below is therefore assembled at runtime from
fragments that do not match any signature on their own.

What is pinned as *current behaviour* (validator unchanged): the gate skips
files over 1,000,000 bytes, files that are not valid UTF-8, and tracked paths
missing from disk; its path rules are case-sensitive and match only ``/``; it
only knows the unencrypted RSA/EC/OPENSSH/plain PEM private-key headers.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / "tools" / "validate_public_ip_boundary.py"
PASS_LINE = "Public IP and credential boundary: PASS (pattern-limited)"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_ip_boundary_under_test", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = _load()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    return module


def _write(root: Path, rel: str, data: str | bytes) -> str:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        target.write_bytes(data)
    else:
        target.write_text(data, encoding="utf-8", newline="")
    return rel


# Runtime-built credential-shaped values (never literal in this file).
def _pem(kind: str = "") -> str:
    return "-----" + "BEGIN " + kind + "PRIVATE" + " KEY-----"


def _aws(suffix_len: int = 16) -> str:
    return "AK" + "IA" + "Q" * suffix_len


def _github_classic(body_len: int = 30, prefix: str = "ghp") -> str:
    return prefix + "_" + "a" * body_len


def _github_pat(body_len: int = 30) -> str:
    return "github" + "_pat_" + "b" * body_len


def _google(body_len: int = 30) -> str:
    return "AI" + "za" + "c" * body_len


SECRETS = {
    "PEM private key": [_pem(), _pem("RSA "), _pem("EC "), _pem("OPENSSH ")],
    "GitHub token": [
        *(_github_classic(prefix="gh" + c) for c in "pousr"),
        _github_pat(),
    ],
    "AWS access key": [_aws()],
    "Google API key": [_google()],
}
CASES = [(kind, value) for kind, values in SECRETS.items() for value in values]


def test_signature_kinds_are_the_four_documented_ones() -> None:
    assert set(_load().CREDENTIAL_SIGNATURES) == set(SECRETS)


# --- forbidden paths ---------------------------------------------------------


def _forbidden_paths() -> list[str]:
    module = _load()
    paths = sorted(module.FORBIDDEN_PATHS)
    paths += [prefix + "data.json" for prefix in module.FORBIDDEN_PREFIXES]
    paths += ["docs/" + part + "/notes.md" for part in module.FORBIDDEN_NAME_PARTS]
    paths += ["x-" + part + ".md" for part in module.FORBIDDEN_NAME_PARTS]
    return paths


@pytest.mark.parametrize("rel", _forbidden_paths())
def test_forbidden_path_is_reported_without_scanning_content(
    gate: ModuleType, tmp_path: Path, rel: str
) -> None:
    _write(tmp_path, rel, "token " + _aws() + "\n")
    assert gate.validate([rel]) == [f"private-only path in public tree: {rel}"]


@pytest.mark.parametrize("rel", _forbidden_paths())
def test_forbidden_path_is_reported_even_when_missing_from_disk(
    gate: ModuleType, rel: str
) -> None:
    assert gate.validate([rel]) == [f"private-only path in public tree: {rel}"]


@pytest.mark.parametrize(
    "rel",
    [
        "worklog.md",
        "Worklog.md",
        "AUTONOMOUS_HANDOFF.MD",
        "Benchmarks/bank_ecp_v1/data.json",
        "benchmarks\\bank_ecp_v1\\data.json",
        "docs\\superpowers\\plans\\2026-08-31-webmcp-authority-compiler.md",
        "BANK-ECP-V1-FOUNDATION.md",
        "sub/WORKLOG.md",
        "benchmarks/bank_ecp_v1",
    ],
)
def test_pinned_case_and_separator_variants_are_not_reported(
    gate: ModuleType, tmp_path: Path, rel: str
) -> None:
    """Pinned: exact, case-sensitive, ``/``-only matching (git emits ``/``)."""
    _write(tmp_path, rel, "clean\n")
    assert gate.validate([rel]) == []


# --- credential signatures ---------------------------------------------------


@pytest.mark.parametrize(("kind", "value"), CASES)
def test_credential_is_reported_once_and_value_is_suppressed(
    gate: ModuleType, tmp_path: Path, kind: str, value: str
) -> None:
    rel = _write(tmp_path, "src/config.txt", f"a = {value}\nb = {value}\n")
    errors = gate.validate([rel])
    assert errors == [f"possible {kind} in {rel}; value suppressed"]
    assert all(value not in error for error in errors)


def test_one_report_per_kind_in_signature_order(
    gate: ModuleType, tmp_path: Path
) -> None:
    body = "\n".join(values[0] for values in reversed(list(SECRETS.values())))
    rel = _write(tmp_path, "mixed.txt", body)
    assert gate.validate([rel]) == [
        f"possible {kind} in {rel}; value suppressed" for kind in SECRETS
    ]


def test_clean_files_and_multiple_paths(gate: ModuleType, tmp_path: Path) -> None:
    clean = _write(tmp_path, "a.md", "nothing here\n")
    dirty = _write(tmp_path, "b/c.py", "k = '" + _google() + "'\n")
    assert gate.validate([clean, dirty, clean]) == [
        f"possible Google API key in {dirty}; value suppressed"
    ]
    assert gate.validate([]) == []


@pytest.mark.parametrize(
    "value",
    [
        _aws(15),
        _aws(15) + "q",  # lowercase breaks [A-Z0-9]{16}
        _aws(17),  # no word boundary after 16 chars
        "x" + _aws(),  # no word boundary before
        _github_classic(29),
        _github_classic(prefix="gh" + "x"),
        _github_pat(29),
        _google(29),
        "-----" + "BEGIN PUBLIC" + " KEY-----",
        "-----" + "BEGIN CERTIFICATE-----",
        "-----" + "BEGIN rsa " + "PRIVATE" + " KEY-----",
    ],
)
def test_near_misses_are_not_reported(
    gate: ModuleType, tmp_path: Path, value: str
) -> None:
    rel = _write(tmp_path, "near.txt", value + "\n")
    assert gate.validate([rel]) == []


# --- pinned skips (current behaviour, validator unchanged) -------------------


@pytest.mark.parametrize(
    "header",
    [_pem("ENCRYPTED "), _pem("DSA "), _pem("PGP ")],
)
def test_pinned_other_pem_headers_are_not_reported(
    gate: ModuleType, tmp_path: Path, header: str
) -> None:
    rel = _write(tmp_path, "key.pem", header + "\n")
    assert gate.validate([rel]) == []


def test_pinned_file_over_one_megabyte_is_skipped(
    gate: ModuleType, tmp_path: Path
) -> None:
    secret = "\n" + _aws() + "\n"
    at_limit = "x" * (1_000_000 - len(secret)) + secret
    over_limit = "x" * (1_000_001 - len(secret)) + secret
    small = _write(tmp_path, "at_limit.txt", at_limit)
    big = _write(tmp_path, "over_limit.txt", over_limit)
    assert (tmp_path / small).stat().st_size == 1_000_000
    assert (tmp_path / big).stat().st_size == 1_000_001
    assert gate.validate([small]) == [
        f"possible AWS access key in {small}; value suppressed"
    ]
    assert gate.validate([big]) == []


@pytest.mark.parametrize(
    "encode",
    [
        pytest.param(lambda text: text.encode("utf-16"), id="utf-16"),
        pytest.param(lambda text: text.encode() + b"\xff", id="stray-0xff"),
        pytest.param(lambda text: b"\xc3" + text.encode(), id="truncated-sequence"),
    ],
)
def test_pinned_non_utf8_file_is_skipped(
    gate: ModuleType, tmp_path: Path, encode: object
) -> None:
    assert callable(encode)
    rel = _write(tmp_path, "blob.bin", encode("k = " + _aws() + "\n"))
    assert gate.validate([rel]) == []


def test_utf8_bom_file_is_still_scanned(gate: ModuleType, tmp_path: Path) -> None:
    rel = _write(tmp_path, "bom.txt", b"\xef\xbb\xbf" + _aws().encode())
    assert gate.validate([rel]) == [
        f"possible AWS access key in {rel}; value suppressed"
    ]


def test_pinned_missing_or_directory_path_is_skipped(
    gate: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "a_dir").mkdir()
    assert gate.validate(["not/on/disk.txt", "a_dir"]) == []


# --- main() and -O -------------------------------------------------------------


@pytest.mark.parametrize("flags", [["-I"], ["-I", "-O"]], ids=["plain", "optimize"])
def test_main_passes_on_the_real_repository(flags: list[str]) -> None:
    proc = subprocess.run(
        [sys.executable, *flags, str(TOOL)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, PASS_LINE + "\n", "")


_PROBE = """
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("g", sys.argv[1])
g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
g.ROOT = Path(sys.argv[2])
g.tracked_paths = lambda: json.loads(sys.argv[3])
print(json.dumps(g.validate(json.loads(sys.argv[3]))))
raise SystemExit(g.main())
"""


@pytest.mark.parametrize("flags", [["-I"], ["-I", "-O"]], ids=["plain", "optimize"])
def test_failures_survive_optimize_mode(tmp_path: Path, flags: list[str]) -> None:
    root = tmp_path / "root"
    paths = [
        _write(root, "WORKLOG.md", "x"),
        _write(root, "cfg.txt", _aws() + "\n" + _pem() + "\n"),
        _write(root, "clean.txt", "ok\n"),
    ]
    probe = tmp_path / "probe.py"
    probe.write_text(_PROBE, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, *flags, str(probe), str(TOOL), str(root), json.dumps(paths)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    expected = [
        "private-only path in public tree: WORKLOG.md",
        "possible PEM private key in cfg.txt; value suppressed",
        "possible AWS access key in cfg.txt; value suppressed",
    ]
    lines = proc.stdout.splitlines()
    assert proc.returncode == 1, proc.stderr
    assert json.loads(lines[0]) == expected
    assert lines[1:] == expected
    assert PASS_LINE not in proc.stdout
