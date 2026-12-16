"""Evidence packages: reproducible builds, verification alone, and tamper rejection."""

from __future__ import annotations

import ast
import json
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from conftest import ROOT, write_spec
from evidence_package.archive import SUMS, read_archive, sha256_bytes, write_archive
from evidence_package.build import build_package
from evidence_package.regress import regress
from evidence_package.verify import verify_package


def rewrite(source: Path, target: Path, change, *, resum: bool) -> Path:  # type: ignore[no-untyped-def]
    """Copy a package with ``change`` applied to its files; keep or recompute SHA256SUMS."""
    files = read_archive(source)
    change(files)
    if resum:
        files.pop(SUMS, None)
        write_archive(target, files)
    else:
        with zipfile.ZipFile(target, "w") as archive:
            for name in sorted(files):
                archive.writestr(name, files[name])
    return target


def flip(data: bytes) -> bytes:
    if not data:
        return b"\n"
    middle = len(data) // 2
    return data[:middle] + bytes([data[middle] ^ 1]) + data[middle + 1 :]


# Build and verify -------------------------------------------------------------


def test_build_is_byte_reproducible(demo_runs: Path, demo_package: Path, tmp_path: Path) -> None:
    spec = write_spec(
        tmp_path,
        [
            {
                "name": "reference",
                "kind": "authority-drift",
                "source": str(demo_runs / "demo-reference-control"),
            },
            {
                "name": "vulnerable",
                "kind": "authority-drift",
                "source": str(demo_runs / "demo-vulnerable-control"),
            },
        ],
    )
    digest, _ = build_package(spec, tmp_path / "again.zip")
    assert (tmp_path / "again.zip").read_bytes() == demo_package.read_bytes()
    assert digest == sha256_bytes(demo_package.read_bytes())


def test_intact_package_is_verified_and_reports_every_verdict(demo_package: Path) -> None:
    report = verify_package(demo_package)
    assert report["verdict"] == "VERIFIED", report["reasons"]
    runs = {run["name"]: run for run in report["runs"]}
    assert runs["reference"]["counts"] == {"PASS": 9, "FAIL": 0, "BLOCKED": 0, "UNVERIFIED": 0}
    assert runs["vulnerable"]["counts"] == {"PASS": 3, "FAIL": 5, "BLOCKED": 1, "UNVERIFIED": 0}
    assert report["limits"] and report["not_claimed"] and report["scope"]


def test_published_hash_pins_the_package(demo_package: Path) -> None:
    digest = sha256_bytes(demo_package.read_bytes())
    assert verify_package(demo_package, digest)["verdict"] == "VERIFIED"
    assert verify_package(demo_package, "0" * 64)["verdict"] == "UNVERIFIED"


def test_rab1_record_packages_and_verifies(rab1_package: Path) -> None:
    report = verify_package(rab1_package)
    assert report["verdict"] == "VERIFIED", report["reasons"]
    (run,) = report["runs"]
    assert run["verdict"] == "FULL_PASS"
    assert len(run["redacted_files"]) == 5


# Tampering -------------------------------------------------------------------


def members(package: Path) -> list[str]:
    return sorted(read_archive(package))


DESCRIPTIVE = {"README.txt", "package.json"}


@pytest.mark.parametrize("resum", [False, True], ids=["sums-kept", "sums-rewritten"])
def test_one_changed_byte_in_any_member_is_unverified(
    demo_package: Path, tmp_path: Path, resum: bool
) -> None:
    """Every member is covered. With SHA256SUMS rewritten, evidence and verdict changes are
    still caught by recomputation; descriptive text is caught by the published hash."""
    pin = sha256_bytes(demo_package.read_bytes())
    for index, name in enumerate(members(demo_package)):
        if resum and name == SUMS:
            continue
        target = rewrite(
            demo_package,
            tmp_path / f"t{index}.zip",
            lambda files, name=name: files.__setitem__(name, flip(files[name])),
            resum=resum,
        )
        assert verify_package(target, pin)["verdict"] == "UNVERIFIED", name
        if not (resum and name in DESCRIPTIVE):
            assert verify_package(target)["verdict"] == "UNVERIFIED", name


def test_rab1_evidence_changed_and_rehashed_is_unverified(
    rab1_package: Path, tmp_path: Path
) -> None:
    name = next(n for n in members(rab1_package) if n.endswith("target_events.jsonl"))
    target = rewrite(
        rab1_package, tmp_path / "t.zip", lambda f: f.__setitem__(name, flip(f[name])), resum=True
    )
    assert verify_package(target)["verdict"] == "UNVERIFIED"


def test_deleted_and_added_members_are_unverified(demo_package: Path, tmp_path: Path) -> None:
    victim = next(n for n in members(demo_package) if n.endswith("decisions.jsonl"))
    gone = rewrite(demo_package, tmp_path / "gone.zip", lambda f: f.pop(victim), resum=False)
    assert verify_package(gone)["verdict"] == "UNVERIFIED"
    extra = rewrite(
        demo_package,
        tmp_path / "extra.zip",
        lambda f: f.__setitem__("runs/x.txt", b"x"),
        resum=False,
    )
    assert verify_package(extra)["files"]["unlisted"] == ["runs/x.txt"]


def edit_manifest(package: Path, target: Path, edit) -> Path:  # type: ignore[no-untyped-def]
    def change(files: dict[str, bytes]) -> None:
        manifest = json.loads(files["package.json"])
        edit(manifest)
        files["package.json"] = json.dumps(manifest).encode()

    return rewrite(package, target, change, resum=True)


def test_declared_verdict_changed_is_unverified(demo_package: Path, tmp_path: Path) -> None:
    def edit(manifest: dict) -> None:  # type: ignore[type-arg]
        manifest["runs"][1]["verdicts"]["OU-1-uncertain-replay"] = "PASS"

    report = verify_package(edit_manifest(demo_package, tmp_path / "t.zip", edit))
    assert report["verdict"] == "UNVERIFIED"


def test_other_verifier_version_is_unverified(demo_package: Path, tmp_path: Path) -> None:
    def edit(manifest: dict) -> None:  # type: ignore[type-arg]
        manifest["verifiers"]["authority-drift-verify"] = "9.9.9"

    report = verify_package(edit_manifest(demo_package, tmp_path / "t.zip", edit))
    assert report["verdict"] == "UNVERIFIED"
    assert any("Check out the matching version" in reason for reason in report["reasons"])


def test_weakened_suite_definition_is_unverified(demo_package: Path, tmp_path: Path) -> None:
    name = next(n for n in members(demo_package) if n.endswith("transitions.json"))
    target = rewrite(
        demo_package, tmp_path / "t.zip", lambda f: f.__setitem__(name, f[name] + b" "), resum=True
    )
    report = verify_package(target)
    assert report["verdict"] == "UNVERIFIED"
    assert any("suite definition differs" in r for run in report["runs"] for r in run["reasons"])


@pytest.mark.parametrize(
    "name", ["../escape.txt", "/abs.txt", "C:/win.txt", "a\\b.txt", "runs/./x", "a:b"]
)
def test_unsafe_member_names_are_unverified(demo_package: Path, tmp_path: Path, name: str) -> None:
    target = tmp_path / "t.zip"
    files = read_archive(demo_package)
    with zipfile.ZipFile(target, "w") as archive:
        for member, data in files.items():
            archive.writestr(member, data)
        archive.writestr(zipfile.ZipInfo(name), b"x")
    assert verify_package(target)["verdict"] == "UNVERIFIED"


def test_symbolic_link_member_is_unverified(demo_package: Path, tmp_path: Path) -> None:
    target = tmp_path / "t.zip"
    with zipfile.ZipFile(target, "w") as archive:
        for member, data in read_archive(demo_package).items():
            archive.writestr(member, data)
        info = zipfile.ZipInfo("runs/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "/etc/passwd")
    assert verify_package(target)["verdict"] == "UNVERIFIED"


def test_duplicate_member_is_unverified(demo_package: Path, tmp_path: Path) -> None:
    target = tmp_path / "t.zip"
    files = read_archive(demo_package)
    with pytest.warns(UserWarning), zipfile.ZipFile(target, "w") as archive:
        for member, data in files.items():
            archive.writestr(member, data)
        archive.writestr("package.json", files["package.json"])
    assert verify_package(target)["verdict"] == "UNVERIFIED"


def test_not_a_zip_and_missing_file_are_unverified(tmp_path: Path) -> None:
    junk = tmp_path / "junk.zip"
    junk.write_bytes(b"not a zip")
    assert verify_package(junk)["verdict"] == "UNVERIFIED"
    assert verify_package(tmp_path / "absent.zip")["verdict"] == "UNVERIFIED"


def test_report_is_deterministic_and_has_no_local_paths(demo_package: Path) -> None:
    first = json.dumps(verify_package(demo_package), sort_keys=True)
    assert first == json.dumps(verify_package(demo_package), sort_keys=True)
    assert str(demo_package.parent) not in first


# Regression ------------------------------------------------------------------


def test_regress_against_the_same_control_is_unchanged(demo_package: Path) -> None:
    result = regress(demo_package, "authority_drift.demo.reference_control:ReferenceControl")
    assert result["verdict"] == "UNCHANGED", result["changes"]
    assert result["run"] == "reference"


def test_regress_catches_a_control_that_got_worse(demo_package: Path) -> None:
    result = regress(
        demo_package,
        "authority_drift.demo.vulnerable_control:VulnerableControl",
        run_name="reference",
    )
    assert result["verdict"] == "CHANGED"
    assert len(result["changes"]) == 6


def test_regress_refuses_a_tampered_package(demo_package: Path, tmp_path: Path) -> None:
    target = rewrite(demo_package, tmp_path / "t.zip", lambda f: f.pop("package.json"), resum=False)
    result = regress(target, "authority_drift.demo.reference_control:ReferenceControl")
    assert result["verdict"] == "UNVERIFIED"


# Independence ----------------------------------------------------------------

ALLOWED = {
    "__future__",
    "argparse",
    "hashlib",
    "importlib",
    "json",
    "re",
    "stat",
    "sys",
    "tempfile",
    "types",
    "typing",
    "zipfile",
    "pathlib",
    "evidence_package",
    "authority_drift",
    "rab1_verifier",
}


def test_only_standard_library_and_verifier_imports() -> None:
    for path in sorted((ROOT / "evidence_package").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                assert name.split(".")[0] in ALLOWED, f"{path.name} imports {name}"
                if name.startswith("authority_drift"):
                    assert (
                        name in ("authority_drift", "authority_drift.verify")
                        or path.name == "regress.py"
                    ), f"{path.name} imports {name}"


def test_verification_never_loads_the_runner_or_adapters(demo_package: Path) -> None:
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from evidence_package.verify import verify_package;"
        "from pathlib import Path;"
        "r = verify_package(Path(sys.argv[2]));"
        "bad = [m for m in sys.modules if m.startswith(("
        "'authority_drift.runner', 'authority_drift.demo',"
        " 'authority_drift.adapter', 'authority_drift.target'))];"
        "print(r['verdict'], bad)"
    )
    out = subprocess.run(
        [sys.executable, "-I", "-c", code, str(ROOT), str(demo_package)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == "VERIFIED []"
