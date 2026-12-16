"""Wrap a scheduled job with Sentry Crons check-ins (stdlib only, no sentry-sdk needed).

    python tools/sentry_cron.py night-runner -- <command> [args...]

Sends `in_progress` before the command and `ok` or `error` after it, with the run time.
The monitor's schedule travels with every check-in (Sentry upserts it), so the schedule
lives here, in the repository, instead of only in the Sentry UI.

Reads SENTRY_DSN. Without it the command just runs. A failed check-in never changes the
command's exit code: monitoring must not break the job it watches.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

Post = Callable[[str, dict[str, Any]], None]

# Night runner window per NIGHT_PLAN.md: 22:00-07:00 Europe/Kyiv.
DEFAULT_SCHEDULE = "0 22 * * *"
DEFAULT_TIMEZONE = "Europe/Kiev"
DEFAULT_MARGIN_MIN = 30
DEFAULT_MAX_RUNTIME_MIN = 540


def checkin_url(dsn: str, slug: str) -> str:
    """Build the Crons check-in URL from a DSN: <scheme>://<key>@<host>/<project_id>."""
    parts = urlsplit(dsn.strip())
    key = parts.username
    project_id = parts.path.rstrip("/").rsplit("/", 1)[-1]
    if not (parts.scheme and key and parts.hostname and project_id.isdigit()):
        raise ValueError("SENTRY_DSN is not a valid Sentry DSN")
    host = parts.hostname + (f":{parts.port}" if parts.port else "")
    return f"{parts.scheme}://{host}/api/{project_id}/cron/{slug}/{key}/"


def _http_post(url: str, payload: dict[str, Any]) -> None:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - fixed https DSN host
        resp.read()


def run(
    slug: str,
    command: Sequence[str],
    monitor_config: dict[str, Any],
    dsn: str | None,
    post: Post = _http_post,
) -> int:
    url = checkin_url(dsn, slug) if dsn else None

    def send(status: str, extra: dict[str, Any] | None = None) -> None:
        if url is None:
            return
        body: dict[str, Any] = {"status": status, "monitor_config": monitor_config}
        body.update(extra or {})
        try:
            post(url, body)
        except Exception as exc:  # noqa: BLE001 - never let monitoring fail the job
            print(f"sentry_cron: check-in '{status}' not sent: {exc}", file=sys.stderr)

    send("in_progress")
    start = time.monotonic()
    try:
        code = subprocess.call(list(command))
    except OSError as exc:
        print(f"sentry_cron: cannot start command: {exc}", file=sys.stderr)
        code = 127
    duration = round(time.monotonic() - start, 3)
    send("ok" if code == 0 else "error", {"duration": duration})
    return code


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("slug", help="monitor slug, e.g. night-runner")
    ap.add_argument("--schedule", default=DEFAULT_SCHEDULE, help="five-field crontab")
    ap.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    ap.add_argument("--margin", type=int, default=DEFAULT_MARGIN_MIN, help="minutes")
    ap.add_argument("--max-runtime", type=int, default=DEFAULT_MAX_RUNTIME_MIN, help="minutes")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="-- command [args...]")
    a = ap.parse_args(argv)
    command = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not command:
        ap.error("give the command to run after --")
    config = {
        "schedule": {"type": "crontab", "value": a.schedule},
        "timezone": a.timezone,
        "checkin_margin": a.margin,
        "max_runtime": a.max_runtime,
        "failure_issue_threshold": 1,
        "recovery_threshold": 1,
    }
    dsn = os.environ.get("SENTRY_DSN", "").strip() or None
    return run(a.slug, command, config, dsn)


if __name__ == "__main__":
    sys.exit(main())
