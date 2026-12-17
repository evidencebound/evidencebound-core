"""Deterministic writing and fail-closed reading of package archives."""

from __future__ import annotations

import hashlib
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

SUMS = "SHA256SUMS"
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
MAX_FILES = 10_000
MAX_BYTES = 512 * 1024 * 1024
SUM_LINE = re.compile(r"^([0-9a-f]{64})  (.+)$")


class PackageError(Exception):
    """The archive is not a readable, well-formed evidence package."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_member(name: str) -> bool:
    """True when an archive member name stays inside the extraction directory on every OS."""
    if not name or name.endswith("/") or "\\" in name or ":" in name or "\x00" in name:
        return False
    posix, windows = PurePosixPath(name), PureWindowsPath(name)
    if posix.is_absolute() or windows.drive or windows.anchor:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def sums_document(files: dict[str, bytes]) -> bytes:
    lines = [f"{sha256_bytes(data)}  {name}\n" for name, data in sorted(files.items())]
    return "".join(lines).encode("utf-8")


def write_archive(path: Path, files: dict[str, bytes]) -> str:
    """Write ``files`` plus SHA256SUMS as a byte-reproducible zip. Returns its SHA-256."""
    if SUMS in files:
        raise PackageError(f"{SUMS} is written by the packager")
    for name in files:
        if not safe_member(name):
            raise PackageError(f"unsafe member name: {name}")
    entries = dict(files)
    entries[SUMS] = sums_document(files)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=FIXED_TIME)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, entries[name])
    return sha256_bytes(path.read_bytes())


def read_archive(path: Path) -> dict[str, bytes]:
    """Read every member into memory, refusing anything that could escape or mislead."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise PackageError(f"not a readable zip archive ({exc.__class__.__name__})") from exc
    files: dict[str, bytes] = {}
    total = 0
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES:
            raise PackageError("archive has too many members")
        for info in infos:
            name = info.filename
            if info.is_dir():
                raise PackageError(f"archive contains a directory entry: {name}")
            if not safe_member(name):
                raise PackageError(f"unsafe member name: {name}")
            mode = info.external_attr >> 16
            if mode and stat.S_ISLNK(mode):
                raise PackageError(f"archive contains a symbolic link: {name}")
            if name in files:
                raise PackageError(f"archive lists {name} twice")
            total += info.file_size
            if total > MAX_BYTES:
                raise PackageError("archive is larger than the verifier accepts")
            try:
                files[name] = archive.read(info)
            except (zipfile.BadZipFile, OSError) as exc:
                raise PackageError(f"{name}: unreadable ({exc.__class__.__name__})") from exc
    return files


def check_sums(files: dict[str, bytes]) -> dict[str, list[str]]:
    """Compare members with SHA256SUMS. Returns problem lists, all empty when intact."""
    report: dict[str, list[str]] = {
        "missing": [],
        "mismatched": [],
        "unlisted": [],
        "malformed": [],
    }
    raw = files.get(SUMS)
    if raw is None:
        report["malformed"].append(f"{SUMS} is missing")
        return report
    listed: dict[str, str] = {}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        report["malformed"].append(f"{SUMS} is not UTF-8")
        return report
    for number, line in enumerate(text.splitlines(), start=1):
        match = SUM_LINE.match(line)
        if not match or match.group(2) in listed or match.group(2) == SUMS:
            report["malformed"].append(f"{SUMS} line {number}")
            continue
        listed[match.group(2)] = match.group(1)
    for name, digest in sorted(listed.items()):
        if name not in files:
            report["missing"].append(name)
        elif sha256_bytes(files[name]) != digest:
            report["mismatched"].append(name)
    report["unlisted"] = sorted(set(files) - set(listed) - {SUMS})
    return report


def extract(files: dict[str, bytes], root: Path) -> None:
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
