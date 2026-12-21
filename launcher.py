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
        _SPLASH.step("Đang mở cửa sổ ứng dụng…", 1.0)
        if not no_browser:
            open_app_window(URL)
        _SPLASH.close()
        return 0

    try:
        srv = ThreadingHTTPServer((HOST, PORT), server.Handler)
    except OSError:
        # Race condition on simultaneous double-click
        if not no_browser:
            open_app_window(URL)
        _SPLASH.close()
        return 0

    srv.daemon_threads = True
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    _SPLASH.step("Đang khởi chạy máy chủ cục bộ…", 0.85)
    # Wait briefly until health endpoint responds before opening app window
    for i in range(50):
        _SPLASH.pump()
        if is_server_running(timeout=0.5):
            break
        time.sleep(0.1)

    _SPLASH.step("Sẵn sàng! Đang mở giao diện…", 1.0)
    if not no_browser:
        open_app_window(URL)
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
