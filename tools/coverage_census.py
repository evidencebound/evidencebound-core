"""Stdlib line and branch census of ``src/evidencebound`` under the pytest suite.

Usage::

    .venv/Scripts/python tools/coverage_census.py [extra pytest args]

It runs pytest in-process with ``sys.monitoring`` LINE and BRANCH events, then
compiles every module under ``src/evidencebound`` and lists:

- executable lines that never ran;
- conditional jumps (``POP_JUMP_*``, ``FOR_ITER``) where fewer than two directions
  were taken.

Each gap must match an entry in ``ALLOWLIST`` below, keyed by kind, file, function
qualname and the stripped source text of the line (not the line number), with a
one-line reason. The tool exits 1 on an unlisted gap or on an allowlist entry that
no longer matches anything (stale), 2 if pytest fails or the interpreter is not
supported, and 0 otherwise. One entry covers every gap of its kind on that line.

No third-party coverage package is used. Only CPython 3.13 is supported, because
bytecode offsets and the BRANCH event differ between versions (3.14 splits BRANCH
into BRANCH_LEFT/BRANCH_RIGHT). The result is only meaningful for a full run; a
pytest subset will report many gaps.
"""

from __future__ import annotations

import dis
import os
import sys
import types
from collections.abc import Iterator
from dataclasses import dataclass

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "src", "evidencebound")
SUPPORTED = (3, 13)


@dataclass(frozen=True)
class Allowed:
    kind: str  # "line" or "branch"
    file: str  # path relative to src/evidencebound, "/" separated
    qualname: str
    text: str  # stripped source line
    reason: str


_STUB = "Protocol method stub; the body is never executed"
_EXCEPT_ALWAYS = "always-matching except: the guarded call can raise only these types"

ALLOWLIST: tuple[Allowed, ...] = (
    # Protocol stubs: structural types, never called.
    *(
        Allowed("line", "persistence.py", f"PersistenceStore.{name}", "...", _STUB)
        for name in (
            "commit_bundle",
            "load_checkpoint",
            "load_verification",
            "load_graph",
            "load_recovery_state",
            "apply_operation",
        )
    ),
    Allowed("line", "signing.py", "ReceiptSigner.sign", "...", _STUB),
    Allowed("line", "signing.py", "ReceiptVerifier.verify", "...", _STUB),
    # Always-matching except clauses: the "no match, re-raise" direction is unreachable.
    Allowed(
        "branch", "graph.py", "DependencyGraph.get", "except KeyError as exc:",
        _EXCEPT_ALWAYS + " (dict lookup -> KeyError)",
    ),
    Allowed(
        "branch", "providers/ed25519.py", "Ed25519Verifier.verify",
        "except InvalidSignature:",
        "verify_signed_receipt passes bytes, so cryptography raises only InvalidSignature;"
        " a direct call with non-bytes raises TypeError (caller misuse, cf. V4)",
    ),
    Allowed(
        "branch", "providers/sqlite.py", "SQLiteStore.commit_bundle", "except Exception:",
        "catch-all rollback handler: every exception matches",
    ),
    Allowed(
        "branch", "providers/sqlite.py", "SQLiteStore.apply_operation", "except Exception:",
        "catch-all rollback handler: every exception matches",
    ),
    Allowed(
        "branch", "providers/sqlite.py", "SQLiteStore.load_graph",
        "except GraphError as exc:",
        _EXCEPT_ALWAYS + " (DependencyGraph() raises only GraphError on bad input)",
    ),
    # Constant conditions given the checks that precede them.
    Allowed(
        "branch", "verification.py", "verify_receipt",
        "and _is_sha256_hex(receipt.checkpoint_digest)",
        "always true: checkpoint_digest was just compared equal to a computed SHA-256 hex",
    ),
    Allowed(
        "branch", "providers/sqlite.py", "SQLiteStore.commit_bundle",
        "if checkpoint.operation_id is not None or operation_id is not None:",
        "always true: reached only when the two operation IDs differ, so one is not None",
    ),
    Allowed(
        "branch", "providers/sqlite.py", "SQLiteStore.commit_bundle",
        "if operation_id is not None and operation_digest is not None:",
        "operation_digest is None exactly when operation_id is None",
    ),
    # json.loads only produces string object keys.
    Allowed(
        "branch", "providers/sqlite.py", "_decode_json_object",
        "if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):",
        "keys from json.loads are always str",
    ),
    Allowed(
        "branch", "providers/sqlite.py", "_object",
        "if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):",
        "values come from json.loads, whose object keys are always str",
    ),
)


@dataclass(frozen=True)
class Gap:
    kind: str
    file: str
    qualname: str
    line: int
    text: str
    detail: str

    def key(self) -> tuple[str, str, str, str]:
        return (self.kind, self.file, self.qualname, self.text)


def _code_objects(code: types.CodeType) -> Iterator[types.CodeType]:
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _code_objects(const)


_GLUE = {"COPY", "TO_BOOL", "POP_TOP", "NOP", "NOT_TAKEN", "CACHE"}


def _condition_line(instructions: list[dis.Instruction], index: int) -> int:
    """Line of the condition a jump tests.

    In a multi-line ``a and b and c`` CPython attributes every jump to the first line
    of the expression; the instruction that computes the operand carries its own line.
    """
    for ins in reversed(instructions[:index]):
        if ins.opname not in _GLUE and ins.positions and ins.positions.lineno:
            return ins.positions.lineno
    jump = instructions[index]
    return jump.positions.lineno if jump.positions and jump.positions.lineno else 0


def _source_files() -> Iterator[str]:
    for root, dirs, files in os.walk(SRC):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files):
            if name.endswith(".py"):
                yield os.path.join(root, name)


def _run_pytest(args: list[str]) -> tuple[int, set[tuple[str, int]], set[tuple[object, ...]]]:
    mon = sys.monitoring
    tool = mon.COVERAGE_ID
    mon.use_tool_id(tool, "evidencebound-census")
    lines: set[tuple[str, int]] = set()
    branches: set[tuple[object, ...]] = set()

    def on_line(code: types.CodeType, line: int) -> object:
        if code.co_filename.startswith(SRC):
            lines.add((code.co_filename, line))
        return mon.DISABLE

    def on_branch(code: types.CodeType, offset: int, dest: int) -> object:
        if code.co_filename.startswith(SRC):
            # Do not DISABLE: that would record only the first direction taken.
            branches.add((code.co_filename, code.co_qualname, code.co_firstlineno, offset, dest))
            return None
        return mon.DISABLE

    mon.register_callback(tool, mon.events.LINE, on_line)
    mon.register_callback(tool, mon.events.BRANCH, on_branch)
    mon.set_events(tool, mon.events.LINE | mon.events.BRANCH)
    try:
        # Imported only now, so that module-level lines of evidencebound are recorded.
        import pytest

        os.chdir(REPO)
        rc = int(pytest.main(["-q", "-o", "addopts=", "-p", "no:cacheprovider", *args]))
    finally:
        mon.set_events(tool, 0)
        mon.register_callback(tool, mon.events.LINE, None)
        mon.register_callback(tool, mon.events.BRANCH, None)
        mon.free_tool_id(tool)
    return rc, lines, branches


def _gaps(lines: set[tuple[str, int]], branches: set[tuple[object, ...]]) -> list[Gap]:
    directions: dict[tuple[object, ...], set[object]] = {}
    for filename, qualname, firstline, offset, dest in branches:
        directions.setdefault((filename, qualname, firstline, offset), set()).add(dest)

    gaps: list[Gap] = []
    for path in _source_files():
        rel = os.path.relpath(path, SRC).replace(os.sep, "/")
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        text_of = source.splitlines()
        top = compile(source, path, "exec")
        hit = {line for (filename, line) in lines if filename == path}
        owner: dict[int, str] = {}
        for code in _code_objects(top):
            for _, _, line in code.co_lines():
                if line:  # None and the pseudo line 0 are not source lines
                    owner[line] = code.co_qualname  # innermost code object wins
            instructions = list(dis.get_instructions(code))
            for index, ins in enumerate(instructions):
                if not (ins.opname.startswith("POP_JUMP") or ins.opname == "FOR_ITER"):
                    continue
                taken = directions.get(
                    (path, code.co_qualname, code.co_firstlineno, ins.offset), set()
                )
                if len(taken) >= 2:
                    continue
                line = _condition_line(instructions, index)
                gaps.append(
                    Gap(
                        "branch", rel, code.co_qualname, line,
                        text_of[line - 1].strip() if line else "",
                        f"{ins.opname}@{ins.offset} directions_taken={len(taken)}",
                    )
                )
        for line in sorted(set(owner) - hit):
            gaps.append(
                Gap("line", rel, owner[line], line, text_of[line - 1].strip(), "not run")
            )
    return gaps


def main(argv: list[str]) -> int:
    if sys.version_info[:2] != SUPPORTED:
        print(
            f"coverage_census: needs CPython {SUPPORTED[0]}.{SUPPORTED[1]}, "
            f"running {sys.version_info[0]}.{sys.version_info[1]}",
            file=sys.stderr,
        )
        return 2
    rc, lines, branches = _run_pytest(argv)
    print(f"CENSUS_PYTEST_RC {rc}")
    if rc != 0:
        print("coverage_census: pytest failed; census not evaluated", file=sys.stderr)
        return 2

    allowed = {(a.kind, a.file, a.qualname, a.text): a for a in ALLOWLIST}
    used: set[tuple[str, str, str, str]] = set()
    unlisted: list[Gap] = []
    allowlisted = 0
    for gap in _gaps(lines, branches):
        if gap.key() in allowed:
            used.add(gap.key())
            allowlisted += 1
        else:
            unlisted.append(gap)
    stale = [a for key, a in allowed.items() if key not in used]

    for gap in unlisted:
        print(
            f"UNLISTED {gap.kind} {gap.file}:{gap.line} {gap.qualname} "
            f"[{gap.detail}] {gap.text}"
        )
    for entry in stale:
        print(f"STALE {entry.kind} {entry.file} {entry.qualname} {entry.text!r}")
    print(
        f"CENSUS allowlisted={allowlisted} allowlist_entries={len(ALLOWLIST)} "
        f"unlisted={len(unlisted)} stale={len(stale)}"
    )
    if unlisted or stale:
        print("CENSUS_FAIL")
        return 1
    print("CENSUS_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
