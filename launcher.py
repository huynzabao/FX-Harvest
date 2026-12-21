"""Single-click desktop entrypoint for FX Harvest (Windows .exe & macOS .app)."""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import signal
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


class _StartupSplash:
    """Lightweight native splash card ('Đang khởi động…') shown while booting."""

    def __init__(self, enabled: bool = True) -> None:
        self._root = None
        self._status_var = None
        self._bar_canvas = None
        self._bar_rect = None
        self._bar_w = 276
        if not enabled:
            return
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("FX Harvest")
            root.overrideredirect(True)
            root.configure(bg="#0f1e36")
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass

            w, h = 324, 118
            sw = root.winfo_screenwidth() or 1280
            sh = root.winfo_screenheight() or 800
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2 - 24)
            root.geometry(f"{w}x{h}+{x}+{y}")

            frame = tk.Frame(
                root,
                bg="#0f1e36",
                highlightbackground="#2563eb",
                highlightthickness=1,
                padx=22,
                pady=18,
            )
            frame.pack(fill="both", expand=True)

            lbl_title = tk.Label(
                frame,
                text="FX Harvest  ·  Đang khởi động…",
                fg="#ffffff",
                bg="#0f1e36",
                font=("Segoe UI", 12, "bold") if sys.platform == "win32" else ("Helvetica", 13, "bold"),
                anchor="w",
            )
            lbl_title.pack(fill="x")

            status_var = tk.StringVar(value="Đang chuẩn bị ứng dụng tra cứu tỷ giá…")
            lbl_sub = tk.Label(
                frame,
                textvariable=status_var,
                fg="#94a3b8",
                bg="#0f1e36",
                font=("Segoe UI", 9) if sys.platform == "win32" else ("Helvetica", 11),
                anchor="w",
                pady=6,
            )
            lbl_sub.pack(fill="x")

            canvas = tk.Canvas(
                frame,
                width=self._bar_w,
                height=5,
                bg="#1e293b",
                 bd=0,
                highlightthickness=0,
            )
            canvas.pack(fill="x", pady=(4, 0))
            rect = canvas.create_rectangle(0, 0, int(self._bar_w * 0.18), 5, fill="#3b82f6", width=0)

            self._root = root
            self._status_var = status_var
            self._bar_canvas = canvas
            self._bar_rect = rect
            self.pump()
        except Exception:
            self._root = None

    def step(self, message: str, progress: float) -> None:
        if self._root is None:
            return
        try:
            if self._status_var is not None:
                self._status_var.set(message)
            if self._bar_canvas is not None and self._bar_rect is not None:
                px = max(12, min(self._bar_w, int(self._bar_w * progress)))
                self._bar_canvas.coords(self._bar_rect, 0, 0, px, 5)
            self.pump()
        except Exception:
            pass

    def pump(self) -> None:
        if self._root is None:
            return
        try:
            self._root.update_idletasks()
            self._root.update()
        except Exception:
            pass

    def close(self) -> None:
        if self._root is None:
            return
        root = self._root
        self._root = None
        try:
            root.withdraw()
            root.update_idletasks()
            root.update()
            root.destroy()
        except Exception:
            pass


_SHOW_SPLASH = (
    __name__ == "__main__"
    and "--no-browser" not in sys.argv
    and "--no-splash" not in sys.argv
)
_SPLASH = _StartupSplash(enabled=_SHOW_SPLASH)
_SPLASH.step("Đang nạp thư viện xử lý sổ ngoại tệ…", 0.35)

# Explicit imports so PyInstaller bundles all dynamically/lazily used modules
import openpyxl  # noqa: F401, E402
import requests  # noqa: F401, E402
import urllib3  # noqa: F401, E402

_SPLASH.step("Đang kết nối dữ liệu 9 ngân hàng…", 0.65)
from fx_app import scrapers  # noqa: F401, E402
from fx_app import server  # noqa: E402

HOST = server.HOST
PORT = server.PORT
APP_VERSION = server.APP_VERSION


def probe_server(port: int = PORT, timeout: float = 0.8) -> tuple[bool, str | None]:
    """Return (is_listening, version_or_none) for 127.0.0.1:port."""
    health_url = f"http://{HOST}:{port}/api/health"
    try:
        with urllib.request.urlopen(health_url, timeout=timeout) as resp:
            if resp.status == 200:
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw)
                    ver = data.get("version")
                    return True, (str(ver) if ver else None)
                except Exception:
                    return True, None
    except Exception:
        pass
    try:
        with socket.create_connection((HOST, port), timeout=min(timeout, 0.4)):
            return True, None
    except OSError:
        return False, None


def stop_stale_server(port: int = PORT) -> None:
    """Stop an older FX Harvest background process holding `port` before starting the new version."""
    shutdown_url = f"http://{HOST}:{port}/api/shutdown"
    try:
        req = urllib.request.Request(shutdown_url, data=b"{}", method="POST")
        with urllib.request.urlopen(req, timeout=0.8):
            pass
    except Exception:
        pass

    for _ in range(5):
        if not probe_server(port, timeout=0.3)[0]:
            return
        time.sleep(0.1)

    protected_pids = {os.getpid(), os.getppid()}
    if sys.platform == "win32":
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            out = subprocess.check_output(
                ["tasklist", "/FI", "IMAGENAME eq FX-Harvest.exe", "/FO", "CSV", "/NH"],
                creationflags=flags,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            for row in csv.reader(io.StringIO(out)):
                if len(row) >= 2 and row[1].isdigit():
                    pid = int(row[1])
                    if pid not in protected_pids:
                        subprocess.run(
                            ["taskkill", "/PID", str(pid), "/F"],
                            creationflags=flags,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=3,
                        )
        except Exception:
            pass
    else:
        try:
            out = subprocess.check_output(
                ["pgrep", "-f", "FX-Harvest|fx_app/server.py"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            for line in out.splitlines():
                line = line.strip()
                if line.isdigit():
                    pid = int(line)
                    if pid not in protected_pids:
                        try:
                            os.kill(pid, signal.SIGTERM)
                        except OSError:
                            pass
        except Exception:
            pass

    for _ in range(15):
        if not probe_server(port, timeout=0.25)[0]:
            return
        time.sleep(0.1)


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

    # Single-instance & version check:
    # - Same APP_VERSION running -> open existing URL immediately.
    # - Older version (e.g. v1.1.0 without version tag) running -> stop stale server and upgrade cleanly.
    listening, running_ver = probe_server(PORT, timeout=0.8)
    if listening and running_ver == APP_VERSION:
        _SPLASH.step("Đang mở cửa sổ ứng dụng…", 1.0)
        if not no_browser:
            open_app_window(f"http://{HOST}:{PORT}/?v={APP_VERSION}")
        _SPLASH.close()
        return 0

    if listening and running_ver != APP_VERSION:
        _SPLASH.step("Đang cập nhật tiến trình phiên bản mới…", 0.76)
        stop_stale_server(PORT)

    srv = None
    bound_port = PORT
    for cand_port in range(PORT, PORT + 20):
        c_listen, c_ver = probe_server(cand_port, timeout=0.3)
        if c_listen and c_ver == APP_VERSION:
            if not no_browser:
                open_app_window(f"http://{HOST}:{cand_port}/?v={APP_VERSION}")
            _SPLASH.close()
            return 0
        try:
            srv = ThreadingHTTPServer((HOST, cand_port), server.Handler)
            bound_port = cand_port
            break
        except OSError:
            continue

    if srv is None:
        if not no_browser:
            open_app_window(f"http://{HOST}:{PORT}/?v={APP_VERSION}")
        _SPLASH.close()
        return 0

    active_url = f"http://{HOST}:{bound_port}/?v={APP_VERSION}"
    srv.daemon_threads = True
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    _SPLASH.step("Đang khởi chạy máy chủ cục bộ…", 0.88)
    for _ in range(50):
        _SPLASH.pump()
        ok, ver = probe_server(bound_port, timeout=0.4)
        if ok and ver == APP_VERSION:
            break
        time.sleep(0.1)

    _SPLASH.step("Sẵn sàng! Đang mở giao diện…", 1.0)
    if not no_browser:
        open_app_window(active_url)
        time.sleep(0.2)
    _SPLASH.close()

    try:
        while thread.is_alive():
            thread.join(timeout=1.0)
    except KeyboardInterrupt:
        srv.shutdown()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
