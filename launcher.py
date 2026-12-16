"""Single-click desktop entrypoint for FX Harvest (Windows .exe & macOS .app)."""
from __future__ import annotations

import io
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path

# Guard stdout/stderr under PyInstaller --noconsole / --windowed
if sys.stdout is None:
    sys.stdout = io.StringIO()
if sys.stderr is None:
    sys.stderr = io.StringIO()

# Explicit imports so PyInstaller bundles all dynamically/lazily used modules
import openpyxl  # noqa: F401
import requests  # noqa: F401
import urllib3  # noqa: F401

from fx_app import scrapers  # noqa: F401
from fx_app import server

HOST = server.HOST
PORT = server.PORT
URL = f"http://{HOST}:{PORT}"
HEALTH_URL = f"{URL}/api/health"


def is_server_running(timeout: float = 1.0) -> bool:
    """Return True if FX Harvest is already serving on 127.0.0.1:8765."""
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as resp:
            if resp.status == 200:
                return True
    except Exception:
        pass
    try:
        with socket.create_connection((HOST, PORT), timeout=min(timeout, 0.5)):
            return True
    except OSError:
        return False


def _find_browser_exe() -> str | None:
    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
            / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Google/Chrome/Application/chrome.exe",
        ]
        for p in candidates:
            if p.is_file():
                return str(p)
        for name in ("msedge", "chrome"):
            found = shutil.which(name)
            if found:
                return found
    elif sys.platform == "darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
        for p in candidates:
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def open_app_window(url: str) -> None:
    """Open URL in standalone Chrome/Edge --app window, falling back to default browser."""
    exe = _find_browser_exe()
    if exe:
        try:
            kwargs: dict = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen([exe, f"--app={url}"], **kwargs)
            return
        except Exception:
            pass
    webbrowser.open(url)


def main() -> int:
    no_browser = "--no-browser" in sys.argv

    # Single-instance check: already running -> focus/open URL and exit cleanly
    if is_server_running(timeout=0.8):
        if not no_browser:
            open_app_window(URL)
        return 0

    try:
        srv = ThreadingHTTPServer((HOST, PORT), server.Handler)
    except OSError:
        # Race condition on simultaneous double-click
        if not no_browser:
            open_app_window(URL)
        return 0

    srv.daemon_threads = True
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    # Wait briefly until health endpoint responds before opening app window
    for _ in range(50):
        if is_server_running(timeout=0.5):
            break
        time.sleep(0.1)

    if not no_browser:
        open_app_window(URL)

    try:
        while thread.is_alive():
            thread.join(timeout=1.0)
    except KeyboardInterrupt:
        srv.shutdown()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
