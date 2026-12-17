"""Print a rendered report to PDF with a local headless Chromium-family browser.

The report is served from 127.0.0.1 together with the site's styles and fonts,
so the PDF uses the same CSS as the page. Nothing leaves the machine. PDF bytes
carry a creation time, so they are not reproducible; the HTML is.
"""

from __future__ import annotations

import functools
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .errors import ReportError

REPORT_PATH = "/__report__/"
CANDIDATES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "chrome",
    "msedge",
)
WINDOWS_PATHS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
)


def find_browser() -> str | None:
    for variable in ("EBREPORT_BROWSER", "BROWSER"):
        value = os.environ.get(variable)
        if value and Path(value).is_file():
            return value
    for name in CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    if sys.platform == "darwin":
        mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if Path(mac).is_file():
            return mac
    for path in WINDOWS_PATHS:
        if Path(path).is_file():
            return path
    return None


class _Handler(SimpleHTTPRequestHandler):
    report: bytes = b""

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0] == REPORT_PATH:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(self.report)))
            self.end_headers()
            self.wfile.write(self.report)
            return
        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def html_to_pdf(html: bytes, out: Path, site_root: Path, timeout: float = 90) -> None:
    browser = find_browser()
    if browser is None:
        raise ReportError("no Chromium-family browser found for PDF output; set EBREPORT_BROWSER")
    handler = type("ReportHandler", (_Handler,), {"report": html})
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(handler, directory=str(site_root))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="ebreport-browser-") as profile:
            command = [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={profile}",
                "--no-pdf-header-footer",
                "--virtual-time-budget=10000",
                f"--print-to-pdf={out}",
                f"http://127.0.0.1:{server.server_address[1]}{REPORT_PATH}",
            ]
            if sys.platform.startswith("linux"):
                # Our own static page on loopback; CI runners often lack user namespaces.
                command.insert(1, "--no-sandbox")
            subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    finally:
        server.shutdown()
        server.server_close()
    if not out.is_file() or not out.read_bytes().startswith(b"%PDF-"):
        raise ReportError("the browser did not produce a PDF")
