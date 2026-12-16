"""Clean-room wheel runner for the external consumer fixture (#22, part 2).

Steps, all inside a fresh temporary workspace outside the repository:

1. Copy a minimal source tree of ``evidencebound-core`` (``pyproject.toml``,
   ``README.md``, ``LICENSE``, ``src/``) and of the consumer package, and build
   one wheel for each with ``python -m build --wheel``. The repository checkout
   itself is never written to.
2. Create a fresh virtual environment and install both wheels with
   ``pip install --no-index --find-links <wheels>``. Nothing comes from an index
   or from the source checkout.
3. Run ``pip check``.
4. With ``PYTHONPATH`` (and related variables) removed and the working directory
   outside the repository, confirm that ``evidencebound`` and
   ``eb_external_consumer`` are imported from the fresh venv's ``site-packages``
   and that no repository path is on ``sys.path``.
5. Run the consumer scenario with ``python -I -m eb_external_consumer.scenario``
   and through the installed ``eb-external-consumer`` console script.

Prints ``EXTERNAL_CONSUMER_PASS`` on success and exits non-zero otherwise.

What this does and does not prove: a maintainer-authored consumer works against
the *installed wheel* using only the public API. It is not evidence of
independent adoption by a third party.

Building the wheels uses ``python -m build`` with build isolation, so the
interpreter running this script needs the ``build`` package and access to
``setuptools>=77`` (from an index or the local pip cache).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CONSUMER_ROOT = REPO / "integrations" / "external_consumer"
PASS_MARKER = "EXTERNAL_CONSUMER_PASS"
SCENARIO_MARKER = "EXTERNAL_CONSUMER_SCENARIO_PASS"
SCRUBBED_ENV = (
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "PYTHONUSERBASE",
    "PYTHONSAFEPATH",
    "VIRTUAL_ENV",
    "PIP_INDEX_URL",
    "PIP_EXTRA_INDEX_URL",
    "PIP_FIND_LINKS",
)
EXPECTED_SUMMARY: dict[str, object] = {
    "recompute": ["analysis", "decision"],
    "reusable": ["source", "report"],
    "requires_verification": [],
    "blocked": ["decision"],
    "gates": {
        "report_reusable": "ALLOW",
        "decision_no_reverification": "BLOCK",
        "decision_only_analysis": "BLOCK",
        "decision_wrong_id_binding": "BLOCK",
        "decision_full_path": "ALLOW",
        "unknown_step": "BLOCK",
    },
}

PROBE = """
import json, sys, sysconfig
import evidencebound, eb_external_consumer
from importlib.metadata import version
print(json.dumps({
    "evidencebound": evidencebound.__file__,
    "consumer": eb_external_consumer.__file__,
    "purelib": sysconfig.get_paths()["purelib"],
    "prefix": sys.prefix,
    "base_prefix": sys.base_prefix,
    "sys_path": sys.path,
    "core_version": version("evidencebound-core"),
}))
"""


class RunnerError(RuntimeError):
    pass


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED_ENV}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    return env


def _run(cmd: list[str], *, cwd: Path, label: str) -> str:
    shown = ["<probe>" if "\n" in part else part for part in cmd]
    print(f"[run] {label}: {' '.join(shown)}", flush=True)
    proc = subprocess.run(
        cmd, cwd=cwd, env=_clean_env(), capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise RunnerError(
            f"{label} failed (exit {proc.returncode})\n--- stdout ---\n{proc.stdout}"
            f"\n--- stderr ---\n{proc.stderr}"
        )
    return proc.stdout


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _venv_bin(venv: Path) -> Path:
    return venv / ("Scripts" if os.name == "nt" else "bin")


def _stage_core(dest: Path) -> Path:
    dest.mkdir(parents=True)
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(REPO / name, dest / name)
    shutil.copytree(
        REPO / "src",
        dest / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
    )
    return dest


def _stage_consumer(dest: Path) -> Path:
    shutil.copytree(
        CONSUMER_ROOT,
        dest,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info", "build", "dist"),
    )
    return dest


def _check_summary(stdout: str, label: str) -> None:
    lines = stdout.strip().splitlines()
    if not lines or lines[-1] != SCENARIO_MARKER:
        raise RunnerError(f"{label}: missing {SCENARIO_MARKER}\n{stdout}")
    summary = json.loads(lines[-2])
    if summary != EXPECTED_SUMMARY:
        raise RunnerError(f"{label}: unexpected summary {summary}")


def run(workspace: Path) -> None:
    if _is_within(workspace, REPO):
        raise RunnerError(f"workspace {workspace} must be outside the repository {REPO}")

    wheels = workspace / "wheels"
    wheels.mkdir()
    core_src = _stage_core(workspace / "stage" / "evidencebound-core")
    consumer_src = _stage_consumer(workspace / "stage" / "eb-external-consumer")
    for project in (core_src, consumer_src):
        _run(
            [sys.executable, "-m", "build", "--wheel", "--outdir", str(wheels), str(project)],
            cwd=workspace,
            label=f"build wheel {project.name}",
        )
    built = sorted(p.name for p in wheels.glob("*.whl"))
    if len(built) != 2:
        raise RunnerError(f"expected two wheels, found {built}")
    print(f"[ok] wheels: {built}")

    venv = workspace / "venv"
    _run([sys.executable, "-m", "venv", str(venv)], cwd=workspace, label="create venv")
    venv_python = _venv_bin(venv) / ("python.exe" if os.name == "nt" else "python")
    _run(
        [
            str(venv_python), "-m", "pip", "install", "--no-index",
            "--find-links", str(wheels), "eb-external-consumer",
        ],
        cwd=workspace,
        label="install wheels",
    )
    _run([str(venv_python), "-m", "pip", "check"], cwd=workspace, label="pip check")
    print("[ok] pip check")

    outside = workspace / "outside"
    outside.mkdir()
    probe = json.loads(
        _run([str(venv_python), "-I", "-c", PROBE], cwd=outside, label="import probe")
    )
    purelib = Path(probe["purelib"])
    for key in ("evidencebound", "consumer"):
        module_file = Path(probe[key])
        if not _is_within(module_file, purelib) or not _is_within(module_file, venv):
            raise RunnerError(
                f"{key} imported from {module_file}, not venv site-packages {purelib}"
            )
        if _is_within(module_file, REPO):
            raise RunnerError(f"{key} imported from the repository: {module_file}")
    leaked = [p for p in probe["sys_path"] if p and _is_within(Path(p), REPO)]
    if leaked:
        raise RunnerError(f"repository paths on sys.path: {leaked}")
    if Path(probe["prefix"]).resolve() == Path(probe["base_prefix"]).resolve():
        raise RunnerError("probe did not run inside a virtual environment")
    print(f"[ok] evidencebound {probe['core_version']} imported from {probe['evidencebound']}")

    scenario_out = _run(
        [
            str(venv_python), "-I", "-B", "-m", "eb_external_consumer.scenario",
            "--db", str(workspace / "scenario.sqlite3"),
        ],
        cwd=outside,
        label="scenario (python -I -m)",
    )
    _check_summary(scenario_out, "scenario (python -I -m)")
    print("[ok] scenario via python -I -m")

    script_name = "eb-external-consumer" + (".exe" if os.name == "nt" else "")
    script = _venv_bin(venv) / script_name
    if not script.is_file():
        raise RunnerError(f"console script not installed: {script}")
    script_out = _run(
        [str(script), "--db", str(workspace / "script.sqlite3")],
        cwd=outside,
        label="scenario (console script)",
    )
    _check_summary(script_out, "scenario (console script)")
    print("[ok] scenario via console script")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--keep", action="store_true", help="keep the temporary workspace for inspection"
    )
    args = parser.parse_args(argv)
    workspace = Path(tempfile.mkdtemp(prefix="eb-external-consumer-"))
    try:
        run(workspace)
    except RunnerError as exc:
        print(f"EXTERNAL_CONSUMER_FAIL: {exc}", file=sys.stderr)
        state = "kept" if args.keep else "removed; rerun with --keep to inspect"
        print(f"workspace: {workspace} ({state})", file=sys.stderr)
        return 1
    finally:
        if not args.keep:
            shutil.rmtree(workspace, ignore_errors=True)
    if args.keep:
        print(f"workspace kept: {workspace}")
    print(PASS_MARKER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
