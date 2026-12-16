"""Contract of the CI supply-chain validator ``tools/validate_supply_chain.py`` (night task T28).

CI runs ``python tools/validate_supply_chain.py dist`` after building the sdist and wheel,
writing ``SHA256SUMS`` and generating the CycloneDX SBOM. These tests build a synthetic
``dist/`` with the stdlib (``zipfile`` wheel, ``tarfile`` sdist) and check two things:

* what holds: the happy path passes, and every negative case fails (non-zero exit, no
  ``SUPPLY_CHAIN_EVIDENCE_VALID``) when run the way CI runs it;
* what is pinned as current behaviour (findings B1-B4 in
  ``docs/findings/2026-12-16-supply-chain-validator.md``): every check is an ``assert``, so
  ``python -O`` / ``PYTHONOPTIMIZE=1`` skips them; ``Requires-Dist`` conditionality is a
  substring test; a boolean SBOM ``version`` passes; some inputs are not inspected at all.
  Semantics are unchanged.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "tools" / "validate_supply_chain.py"
WORKFLOWS = ROOT / ".github" / "workflows"

VERSION = "0.4.0"
WHEEL = f"evidencebound_core-{VERSION}-py3-none-any.whl"
SDIST = f"evidencebound_core-{VERSION}.tar.gz"
SBOM = "evidencebound-core.sbom.cdx.json"
VALID_LINE = "SUPPLY_CHAIN_EVIDENCE_VALID"
CONDITIONAL_REQUIREMENT = 'cryptography>=46; extra == "crypto"'


def _load_validator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("validate_supply_chain_t28", VALIDATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = _load_validator()


# ---------------------------------------------------------------------------
# Synthetic dist/ builder
# ---------------------------------------------------------------------------


def metadata_text(
    name: str = "evidencebound-core",
    version: str = VERSION,
    requires: tuple[str, ...] = (CONDITIONAL_REQUIREMENT,),
) -> str:
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    lines += [f"Requires-Dist: {requirement}" for requirement in requires]
    return "\n".join(lines) + "\n\n"


def write_wheel(path: Path, metadata: tuple[str, ...] = (metadata_text(),)) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("evidencebound/__init__.py", "")
        for index, text in enumerate(metadata):
            prefix = "" if index == 0 else f"vendored{index}/"
            archive.writestr(f"{prefix}evidencebound_core-{VERSION}.dist-info/METADATA", text)


def write_sdist(path: Path) -> None:
    payload = metadata_text().encode("utf-8")
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo(f"evidencebound_core-{VERSION}/PKG-INFO")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))


def valid_sbom() -> dict[str, Any]:
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": "urn:uuid:3e671687-395b-41f5-a30f-a58921a69b79",
        "version": 1,
        "components": [],
        "vulnerabilities": [],
    }


def sum_lines(dist: Path) -> list[str]:
    """``sha256sum *.tar.gz *.whl | sort`` as CI writes it (two spaces, sorted)."""
    artifacts = sorted([*dist.glob("*.tar.gz"), *dist.glob("*.whl")])
    return sorted(f"{validator.sha256(path)}  {path.name}" for path in artifacts)


def write_sums(dist: Path, lines: list[str], ending: str = "\n") -> None:
    (dist / "SHA256SUMS").write_bytes(("".join(line + ending for line in lines)).encode())


def write_sbom(dist: Path, document: object) -> None:
    (dist / SBOM).write_text(json.dumps(document), encoding="utf-8")


def build_dist(root: Path) -> Path:
    dist = root / "dist"
    dist.mkdir()
    write_wheel(dist / WHEEL)
    write_sdist(dist / SDIST)
    write_sums(dist, sum_lines(dist))
    write_sbom(dist, valid_sbom())
    return dist


def rehash(dist: Path) -> None:
    write_sums(dist, sum_lines(dist))


# ---------------------------------------------------------------------------
# Running the CLI the way CI does, and with optimisation
# ---------------------------------------------------------------------------

MODES = ("plain", "-O", "PYTHONOPTIMIZE=1")


def run_cli(dist: Path, mode: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    if mode == "plain":
        args = [sys.executable, "-I", str(VALIDATOR), str(dist)]
    elif mode == "-O":
        args = [sys.executable, "-I", "-O", str(VALIDATOR), str(dist)]
    else:
        # -I would ignore PYTHONOPTIMIZE, so this mode runs without it (cwd is outside the repo).
        env["PYTHONOPTIMIZE"] = "1"
        args = [sys.executable, str(VALIDATOR), str(dist)]
    return subprocess.run(
        args, capture_output=True, text=True, env=env, cwd=cwd, timeout=60, check=False
    )


def accepted(result: subprocess.CompletedProcess[str]) -> bool:
    return result.returncode == 0 and VALID_LINE in result.stdout.splitlines()


# ---------------------------------------------------------------------------
# Negative cases: (id, mutation of a valid dist, plain-mode error text)
# ---------------------------------------------------------------------------


def _zero_first_digest(dist: Path) -> None:
    lines = sum_lines(dist)
    lines[0] = "0" * 64 + lines[0][64:]
    write_sums(dist, lines)


def _replace_wheel(dist: Path, **kwargs: Any) -> None:
    (dist / WHEEL).unlink()
    write_wheel(dist / WHEEL, **kwargs)
    rehash(dist)


def _requires(*requirements: str) -> Callable[[Path], None]:
    return lambda d: _replace_wheel(d, metadata=(metadata_text(requires=requirements),))


def _sbom(**changes: Any) -> Callable[[Path], None]:
    def mutate(dist: Path) -> None:
        document = valid_sbom()
        for key, value in changes.items():
            if value is _DELETE:
                document.pop(key)
            else:
                document[key] = value
        write_sbom(dist, document)

    return mutate


_DELETE = object()


def _add_artifact(name: str, payload: bytes = b"x") -> Callable[[Path], None]:
    def mutate(dist: Path) -> None:
        (dist / name).write_bytes(payload)
        rehash(dist)

    return mutate


def _rename(old: str, new: str) -> Callable[[Path], None]:
    def mutate(dist: Path) -> None:
        (dist / old).rename(dist / new)
        rehash(dist)

    return mutate


def _remove(name: str, rehash_after: bool = True) -> Callable[[Path], None]:
    def mutate(dist: Path) -> None:
        (dist / name).unlink()
        if rehash_after:
            rehash(dist)

    return mutate


def _sums(transform: Callable[[list[str]], list[str]]) -> Callable[[Path], None]:
    return lambda d: write_sums(d, transform(sum_lines(d)))


NEGATIVE_CASES: dict[str, tuple[Callable[[Path], None], str]] = {
    # SHA256SUMS
    "checksum_mismatch": (_zero_first_digest, "checksum mismatch"),
    "missing_manifest": (_remove("SHA256SUMS", rehash_after=False), "missing checksum manifest"),
    "missing_subject": (_sums(lambda ls: ls[:1]), "checksum subjects"),
    "extra_subject": (_sums(lambda ls: [*ls, "a" * 64 + "  other.whl"]), "checksum subjects"),
    "duplicate_line": (_sums(lambda ls: [*ls, ls[0]]), "duplicate checksum subject"),
    "slash_in_path": (_sums(lambda ls: [ls[0][:66] + "dist/" + ls[0][66:], ls[1]]), "invalid"),
    "backslash_in_path": (_sums(lambda ls: [ls[0][:66] + "dist\\" + ls[0][66:], ls[1]]), "invalid"),
    "uppercase_digest": (_sums(lambda ls: [ls[0][:64].upper() + ls[0][64:], ls[1]]), "invalid"),
    "single_space": (_sums(lambda ls: [ls[0][:64] + ls[0][65:], ls[1]]), "invalid"),
    "binary_marker": (_sums(lambda ls: [ls[0][:65] + "*" + ls[0][66:], ls[1]]), "invalid"),
    "blank_line": (_sums(lambda ls: [ls[0], "", ls[1]]), "invalid"),
    # wheel METADATA
    "two_metadata_files": (
        lambda d: _replace_wheel(d, metadata=(metadata_text(), metadata_text())),
        "expected one wheel METADATA",
    ),
    "no_metadata_file": (lambda d: _replace_wheel(d, metadata=()), "expected one wheel METADATA"),
    "wrong_name": (
        lambda d: _replace_wheel(d, metadata=(metadata_text(name="evidencebound-kore"),)),
        "evidencebound-kore",
    ),
    "wrong_version": (
        lambda d: _replace_wheel(d, metadata=(metadata_text(version="0.4.1"),)),
        "0.4.1",
    ),
    "unconditional_requires_dist": (_requires("requests>=2"), "unconditional Requires-Dist"),
    "marker_without_spaces": (_requires('cryptography; extra=="crypto"'), "unconditional"),
    "python_version_marker_only": (
        _requires('tomli; python_version < "3.11"'),
        "unconditional",
    ),
    # SBOM
    "sbom_missing": (_remove(SBOM, rehash_after=False), "missing/empty SBOM"),
    "sbom_empty": (lambda d: (d / SBOM).write_bytes(b""), "missing/empty SBOM"),
    "sbom_not_object": (lambda d: write_sbom(d, []), "root must be an object"),
    "sbom_wrong_format": (_sbom(bomFormat="SPDX"), "SPDX"),
    "sbom_no_spec_version": (_sbom(specVersion=_DELETE), "specVersion"),
    "sbom_empty_spec_version": (_sbom(specVersion=""), "specVersion"),
    "sbom_numeric_spec_version": (_sbom(specVersion=1.6), "specVersion"),
    "sbom_empty_serial": (_sbom(serialNumber=""), "serialNumber"),
    "sbom_numeric_serial": (_sbom(serialNumber=7), "serialNumber"),
    "sbom_version_zero": (_sbom(version=0), "invalid CycloneDX version"),
    "sbom_version_negative": (_sbom(version=-1), "invalid CycloneDX version"),
    "sbom_version_string": (_sbom(version="1"), "invalid CycloneDX version"),
    "sbom_version_float": (_sbom(version=1.0), "invalid CycloneDX version"),
    "sbom_version_missing": (_sbom(version=_DELETE), "invalid CycloneDX version"),
    "sbom_components_object": (_sbom(components={}), "components must be a list"),
    "sbom_vulnerabilities_object": (_sbom(vulnerabilities={}), "vulnerabilities must be a list"),
    # artifact set
    "no_wheel": (_remove(WHEEL), "exactly one wheel"),
    "two_wheels": (
        lambda d: _add_artifact(
            f"evidencebound_core-{VERSION}-py2-none-any.whl", (d / WHEEL).read_bytes()
        )(d),
        "exactly one wheel",
    ),
    "no_sdist": (_remove(SDIST), "exactly one sdist"),
    "two_sdists": (
        _add_artifact(f"evidencebound_core-{VERSION}.post1.tar.gz"),
        "exactly one sdist",
    ),
    "wrong_artifact_prefix": (
        _rename(SDIST, "evidencebound_kore-0.4.0.tar.gz"),
        "evidencebound_kore",
    ),
    "dist_not_a_directory": (lambda d: None, "not a dist directory"),
}

# Observed (T28): the negative cases that `python -O` / `PYTHONOPTIMIZE=1` accept with
# `SUPPLY_CHAIN_EVIDENCE_VALID` and exit 0 (finding B1). Every other case still fails there,
# but only because a later line happens to raise (KeyError, IndexError, AttributeError ...).
OPTIMIZED_FAIL_OPEN = frozenset(
    {
        "checksum_mismatch",
        "extra_subject",
        "duplicate_line",
        "two_metadata_files",
        "wrong_name",
        "wrong_version",
        "unconditional_requires_dist",
        "marker_without_spaces",
        "python_version_marker_only",
        "sbom_wrong_format",
        "sbom_no_spec_version",
        "sbom_empty_spec_version",
        "sbom_numeric_spec_version",
        "sbom_empty_serial",
        "sbom_numeric_serial",
        "sbom_version_zero",
        "sbom_version_negative",
        "sbom_version_string",
        "sbom_version_float",
        "sbom_version_missing",
        "sbom_components_object",
        "sbom_vulnerabilities_object",
        "two_wheels",
        "two_sdists",
        "wrong_artifact_prefix",
    }
)


def negative_dist(tmp_path: Path, case: str) -> Path:
    dist = build_dist(tmp_path)
    if case == "dist_not_a_directory":
        target = tmp_path / "not-a-dir"
        target.write_text("x", encoding="utf-8")
        return target
    NEGATIVE_CASES[case][0](dist)
    return dist


# ---------------------------------------------------------------------------
# What holds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_happy_path_is_accepted_with_the_documented_output(tmp_path: Path, mode: str) -> None:
    dist = build_dist(tmp_path)
    result = run_cli(dist, mode, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    wheel_digest = hashlib.sha256((dist / WHEEL).read_bytes()).hexdigest()
    sdist_digest = hashlib.sha256((dist / SDIST).read_bytes()).hexdigest()
    assert result.stdout.splitlines() == [
        f"ARTIFACT_SHA256 {SDIST} {sdist_digest}",
        f"ARTIFACT_SHA256 {WHEEL} {wheel_digest}",
        f"WHEEL_METADATA name=evidencebound-core version={VERSION}",
        "UNCONDITIONAL_REQUIRES_DIST=0",
        "SBOM_VALID format=CycloneDX spec=1.6 components=0 vulnerabilities=0",
        VALID_LINE,
    ]


def test_happy_path_accepts_sbom_without_optional_fields(tmp_path: Path) -> None:
    dist = build_dist(tmp_path)
    write_sbom(dist, {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 3})
    assert accepted(run_cli(dist, "plain", cwd=tmp_path))


def test_negative_case_table_is_complete() -> None:
    assert OPTIMIZED_FAIL_OPEN <= set(NEGATIVE_CASES)
    assert len(NEGATIVE_CASES) == 40


@pytest.mark.parametrize("case", sorted(NEGATIVE_CASES))
def test_negative_case_is_rejected_when_run_as_ci_runs_it(tmp_path: Path, case: str) -> None:
    dist = negative_dist(tmp_path, case)
    result = run_cli(dist, "plain", cwd=tmp_path)
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert VALID_LINE not in result.stdout
    assert "AssertionError" in result.stderr
    assert NEGATIVE_CASES[case][1] in result.stderr


def test_expected_version_matches_pyproject() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"$', text, re.MULTILINE)
    assert match is not None
    assert validator._EXPECTED_VERSION == match.group(1) == VERSION
    assert validator._EXPECTED_NAME == "evidencebound-core"


def test_ci_runs_the_validator_without_optimisation() -> None:
    """B1 is not reachable in CI today: no workflow sets -O or PYTHONOPTIMIZE."""
    invocations = []
    for workflow in sorted(WORKFLOWS.glob("*.yml")):
        text = workflow.read_text(encoding="utf-8")
        assert "PYTHONOPTIMIZE" not in text, workflow.name
        invocations += [
            line.strip() for line in text.splitlines() if "validate_supply_chain.py" in line
        ]
    assert invocations, "no workflow runs the supply-chain validator"
    assert set(invocations) == {"run: python tools/validate_supply_chain.py dist"}


@pytest.mark.parametrize(
    "requirement",
    [
        'cryptography>=46; extra == "crypto"',
        "cryptography>=46 ; extra == 'crypto'",
        'cryptography; python_version >= "3.10" and extra == "crypto"',
        'cryptography; (extra == "crypto")',
    ],
)
def test_extra_markers_count_as_conditional(tmp_path: Path, requirement: str) -> None:
    wheel = tmp_path / WHEEL
    write_wheel(wheel, metadata=(metadata_text(requires=(requirement,)),))
    validator.validate_wheel_metadata(wheel)


@pytest.mark.parametrize(
    "requirement",
    [
        "requests",
        "requests>=2",
        "requests (>=2)",
        'tomli; python_version < "3.11"',
        'pywin32; sys_platform == "win32"',
        'cryptography; extra != "crypto"',
        'cryptography; extra=="crypto"',
        'cryptography; extra  ==  "crypto"',
    ],
)
def test_other_markers_count_as_unconditional(tmp_path: Path, requirement: str) -> None:
    """Markers without the exact substring ``extra ==`` are rejected (fail closed, strict)."""
    wheel = tmp_path / WHEEL
    write_wheel(wheel, metadata=(metadata_text(requires=(requirement,)),))
    with pytest.raises(AssertionError, match="unconditional Requires-Dist"):
        validator.validate_wheel_metadata(wheel)


# ---------------------------------------------------------------------------
# Pinned current behaviour (findings B1-B4)
# ---------------------------------------------------------------------------


def test_pinned_b1_every_check_is_an_assert() -> None:
    tree = ast.parse(VALIDATOR.read_text(encoding="utf-8"))
    asserts = [node for node in ast.walk(tree) if isinstance(node, ast.Assert)]
    raises = [node for node in ast.walk(tree) if isinstance(node, ast.Raise)]
    exits = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, (ast.Name, ast.Attribute))
        and getattr(node.func, "id", getattr(node.func, "attr", "")) in {"exit", "SystemExit"}
    ]
    assert len(asserts) == 21
    assert raises == [] and exits == []


@pytest.mark.parametrize("mode", ["-O", "PYTHONOPTIMIZE=1"])
@pytest.mark.parametrize("case", sorted(NEGATIVE_CASES))
def test_pinned_b1_optimised_run_skips_the_checks(tmp_path: Path, case: str, mode: str) -> None:
    dist = negative_dist(tmp_path, case)
    result = run_cli(dist, mode, cwd=tmp_path)
    assert "AssertionError" not in result.stderr
    if case in OPTIMIZED_FAIL_OPEN:
        assert accepted(result), (result.stdout, result.stderr)
    else:
        assert result.returncode == 1, (result.stdout, result.stderr)
        assert VALID_LINE not in result.stdout
        assert "Traceback" in result.stderr


@pytest.mark.parametrize(
    "requirement",
    [
        'evil; python_version > "3" or extra == "x"',
        'evil; extra == "x" or sys_platform != "none"',
        'evil; os_name != "extra == "',
    ],
)
def test_pinned_b2_extra_substring_anywhere_counts_as_conditional(
    tmp_path: Path, requirement: str
) -> None:
    dist = build_dist(tmp_path)
    _requires(requirement)(dist)
    result = run_cli(dist, "plain", cwd=tmp_path)
    assert accepted(result), result.stderr
    assert "UNCONDITIONAL_REQUIRES_DIST=0" in result.stdout.splitlines()


def test_pinned_b3_boolean_sbom_version_is_accepted(tmp_path: Path) -> None:
    dist = build_dist(tmp_path)
    write_sbom(dist, {**valid_sbom(), "version": True})
    assert accepted(run_cli(dist, "plain", cwd=tmp_path))


def test_b3_boolean_false_sbom_version_is_rejected(tmp_path: Path) -> None:
    dist = build_dist(tmp_path)
    write_sbom(dist, {**valid_sbom(), "version": False})
    assert not accepted(run_cli(dist, "plain", cwd=tmp_path))


def test_pinned_b4_crlf_manifest_is_accepted(tmp_path: Path) -> None:
    dist = build_dist(tmp_path)
    write_sums(dist, sum_lines(dist), ending="\r\n")
    assert accepted(run_cli(dist, "plain", cwd=tmp_path))


def test_pinned_b4_sdist_contents_are_not_inspected(tmp_path: Path) -> None:
    dist = build_dist(tmp_path)
    (dist / SDIST).write_bytes(b"not a gzip archive")
    rehash(dist)
    assert accepted(run_cli(dist, "plain", cwd=tmp_path))


def test_pinned_b4_files_outside_the_artifact_globs_are_ignored(tmp_path: Path) -> None:
    dist = build_dist(tmp_path)
    (dist / f"evidencebound_core-{VERSION}.zip").write_bytes(b"unlisted sdist")
    (dist / "install.sh").write_text("echo unlisted\n", encoding="utf-8")
    assert accepted(run_cli(dist, "plain", cwd=tmp_path))
