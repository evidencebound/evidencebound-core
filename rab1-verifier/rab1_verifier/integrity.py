"""Evidence integrity: every retained file is listed, present and unchanged."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

MANIFEST_LINE = re.compile(r"^([0-9a-f]{64}) [ *](.+)$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_relative(path: str) -> bool:
    """True when ``path`` names a place inside the run directory on every OS."""
    if not path or "\\" in path or ":" in path or "\x00" in path:
        return False
    posix = PurePosixPath(path)
    windows = PureWindowsPath(path)
    if posix.is_absolute() or windows.drive or windows.anchor:
        return False
    return ".." not in posix.parts


NEVER_REDACTED = ("verdict.json",)


def may_redact(path: str, redactable: list[str] | None) -> bool:
    """Scenario rows and the retained verdict are never redacted; a frozen run may narrow it."""
    if path in NEVER_REDACTED or path.endswith(".jsonl"):
        return False
    return redactable is None or path in redactable


def _inside(run_dir: Path, candidate: Path) -> bool:
    try:
        candidate.resolve().relative_to(run_dir.resolve())
    except ValueError:
        return False
    return True


def _files_on_disk(run_dir: Path) -> tuple[set[str], list[str]]:
    files: set[str] = set()
    links: list[str] = []
    for root, dirs, names in os.walk(run_dir, followlinks=False):
        base = Path(root)
        for name in list(dirs):
            if (base / name).is_symlink():
                links.append((base / name).relative_to(run_dir).as_posix())
                dirs.remove(name)
        for name in names:
            item = base / name
            rel = item.relative_to(run_dir).as_posix()
            if item.is_symlink():
                links.append(rel)
            else:
                files.add(rel)
    return files, sorted(links)


def check_integrity(
    run_dir: Path,
    *,
    manifest_name: str,
    path_prefix: str,
    pinned_manifest_sha256: str | None,
    redaction: dict[str, Any] | None = None,
    redactable: list[str] | None = None,
    ignore: tuple[str, ...] = (),
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "evidence_manifest": manifest_name,
        "evidence_manifest_sha256": None,
        "pinned_manifest_sha256": pinned_manifest_sha256,
        "pin_matches": None,
        "listed": 0,
        "unchanged": 0,
        "redacted": [],
        "missing": [],
        "mismatched": [],
        "unlisted": [],
        "unsafe": [],
        "problems": [],
        "pass": False,
    }
    problems: list[str] = result["problems"]
    manifest_path = run_dir / manifest_name
    if not manifest_path.is_file() or manifest_path.is_symlink():
        problems.append("evidence manifest is missing")
        return result

    raw = manifest_path.read_bytes()
    manifest_sha = hashlib.sha256(raw).hexdigest()
    result["evidence_manifest_sha256"] = manifest_sha
    if pinned_manifest_sha256 is not None:
        result["pin_matches"] = manifest_sha == pinned_manifest_sha256
        if not result["pin_matches"]:
            problems.append("evidence manifest differs from the pinned frozen manifest")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        problems.append("evidence manifest is not UTF-8")
        return result

    entries: dict[str, str] = {}
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        match = MANIFEST_LINE.match(line)
        if not match:
            problems.append(f"evidence manifest line {line_no} is malformed")
            continue
        digest, listed_path = match.groups()
        if not listed_path.startswith(path_prefix):
            result["unsafe"].append(listed_path)
            continue
        rel = listed_path[len(path_prefix) :]
        if not safe_relative(rel) or not _inside(run_dir, run_dir / rel):
            result["unsafe"].append(listed_path)
            continue
        if rel in entries:
            problems.append(f"evidence manifest lists {rel} twice")
            continue
        entries[rel] = digest
    result["listed"] = len(entries)
    if not entries:
        problems.append("evidence manifest lists no files")

    redacted: dict[str, dict[str, Any]] = {}
    if redaction is not None:
        for item in redaction.get("redacted", []):
            path = str(item.get("path", ""))
            if not may_redact(path, redactable):
                problems.append(f"redaction record names a file that may not be redacted: {path}")
            elif path not in entries:
                problems.append(f"redaction record names an unlisted file: {path}")
            elif item.get("original_sha256") != entries[path]:
                problems.append(f"redaction record original hash differs from the manifest: {path}")
            else:
                redacted[path] = item

    for rel, digest in sorted(entries.items()):
        target = run_dir / rel
        if target.is_symlink():
            result["unsafe"].append(rel)
            continue
        if not target.is_file():
            result["missing"].append(rel)
            continue
        actual = sha256_file(target)
        if actual == digest:
            result["unchanged"] += 1
        elif rel in redacted and actual == redacted[rel].get("redacted_sha256"):
            result["redacted"].append(rel)
        else:
            result["mismatched"].append(rel)

    on_disk, links = _files_on_disk(run_dir)
    result["unsafe"].extend(link for link in links if link not in result["unsafe"])
    skip = {manifest_name, *ignore}
    result["unlisted"] = sorted(on_disk - set(entries) - skip)
    result["unsafe"] = sorted(set(result["unsafe"]))

    result["pass"] = not (
        problems
        or result["missing"]
        or result["mismatched"]
        or result["unlisted"]
        or result["unsafe"]
    )
    return result
