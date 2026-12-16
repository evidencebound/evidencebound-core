"""tools/sentry_cron.py reports a scheduled run to Sentry Crons and never breaks the run.

No network: every check-in goes to a recording fake.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("sentry_cron", ROOT / "tools" / "sentry_cron.py")
assert _spec and _spec.loader
sentry_cron = importlib.util.module_from_spec(_spec)
sys.modules["sentry_cron"] = sentry_cron
_spec.loader.exec_module(sentry_cron)

DSN = "https://abc123@o1.ingest.de.sentry.io/42"
CONFIG = {"schedule": {"type": "crontab", "value": "0 22 * * *"}, "timezone": "Europe/Kiev"}
OK = [sys.executable, "-c", "pass"]
FAIL = [sys.executable, "-c", "raise SystemExit(3)"]


class Recorder:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail

    def __call__(self, url: str, payload: dict[str, Any]) -> None:
        self.calls.append((url, payload))
        if self.fail:
            raise OSError("network down")


def test_checkin_url_from_dsn() -> None:
    url = sentry_cron.checkin_url(DSN, "night-runner")
    assert url == "https://o1.ingest.de.sentry.io/api/42/cron/night-runner/abc123/"


@pytest.mark.parametrize(
    "bad", ["", "not a dsn", "https://o1.ingest.sentry.io/42", "https://k@h/x"]
)
def test_invalid_dsn_is_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        sentry_cron.checkin_url(bad, "night-runner")


def test_success_sends_in_progress_then_ok_with_schedule() -> None:
    rec = Recorder()
    assert sentry_cron.run("night-runner", OK, CONFIG, DSN, post=rec) == 0
    statuses = [p["status"] for _, p in rec.calls]
    assert statuses == ["in_progress", "ok"]
    assert all(p["monitor_config"] == CONFIG for _, p in rec.calls)
    assert rec.calls[1][1]["duration"] >= 0


def test_failure_reports_error_and_keeps_exit_code() -> None:
    rec = Recorder()
    assert sentry_cron.run("night-runner", FAIL, CONFIG, DSN, post=rec) == 3
    assert [p["status"] for _, p in rec.calls] == ["in_progress", "error"]


def test_network_failure_never_changes_exit_code() -> None:
    rec = Recorder(fail=True)
    assert sentry_cron.run("night-runner", OK, CONFIG, DSN, post=rec) == 0
    assert sentry_cron.run("night-runner", FAIL, CONFIG, DSN, post=rec) == 3


def test_without_dsn_the_command_just_runs() -> None:
    rec = Recorder()
    assert sentry_cron.run("night-runner", FAIL, CONFIG, None, post=rec) == 3
    assert rec.calls == []


def test_missing_command_reports_error() -> None:
    rec = Recorder()
    code = sentry_cron.run("night-runner", ["/nonexistent/binary-xyz"], CONFIG, DSN, post=rec)
    assert code == 127
    assert rec.calls[-1][1]["status"] == "error"


def test_cli_defaults_match_the_night_window(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(slug: str, command: list[str], config: dict[str, Any], dsn: str | None) -> int:
        seen.update(slug=slug, command=command, config=config, dsn=dsn)
        return 0

    monkeypatch.setattr(sentry_cron, "run", fake_run)
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert sentry_cron.main(["night-runner", "--", "echo", "hi"]) == 0
    assert seen["command"] == ["echo", "hi"]
    assert seen["config"]["schedule"] == {"type": "crontab", "value": "0 22 * * *"}
    assert seen["config"]["timezone"] == "Europe/Kiev"
    assert seen["config"]["max_runtime"] == 540
    assert seen["dsn"] is None
