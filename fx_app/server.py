"""FX Harvest – máy chủ cục bộ cào tỷ giá VCB & Eximbank.

Chạy:  python3 fx_app/server.py   rồi mở http://127.0.0.1:8765
Chỉ cần: requests, openpyxl (đã có sẵn cùng pandas).
"""
from __future__ import annotations

import io
import json
import mimetypes
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).parent))
import scrapers  # noqa: E402

STATIC = Path(__file__).parent / "static"
HOST, PORT = "127.0.0.1", 8765
MAX_DAYS = 800
WORKERS = 6


class ClientGone(Exception):
    pass


class Handler(BaseHTTPRequestHandler):
    server_version = "FXHarvest/1.0"

    def log_message(self, fmt, *args):  # gọn log
        sys.stderr.write("· %s\n" % (fmt % args))

    # ------------------------------------------------------------ helpers --
    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _static(self, rel: str):
        path = (STATIC / rel).resolve()
        if not str(path).startswith(str(STATIC.resolve())) or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _sse(self, event: dict):
        try:
            self.wfile.write(
                f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8")
            )
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            raise ClientGone()

    # ------------------------------------------------------------- routes --
    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self._static("index.html")
        if u.path in ("/app.css", "/app.js"):
            return self._static(u.path.lstrip("/"))
        if u.path.startswith("/static/"):
            return self._static(u.path[len("/static/"):])
        if u.path == "/api/scrape":
            return self._scrape(parse_qs(u.query))
        if u.path == "/api/health":
            return self._json({"ok": True, "today": date.today().isoformat()})
        self.send_error(404)

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if u.path == "/api/export":
            return self._export(json.loads(raw or b"{}"))
        if u.path == "/api/cache/clear":
            return self._json({"removed": scrapers.clear_cache()})
        self.send_error(404)

    # ------------------------------------------------------------- scrape --
    def _scrape(self, q):
        def one(k, default=""):
            return (q.get(k) or [default])[0]

        try:
            start = scrapers.parse_date(one("start"))
            end = scrapers.parse_date(one("end", one("start")))
        except ValueError:
            return self._json({"error": "Ngày không hợp lệ"}, 400)
        if end < start:
            start, end = end, start
        today = date.today()
        if end > today:
            end = today
        banks = [b for b in one("banks", "vcb,exim").split(",") if b in scrapers.BANKS]
        if not banks:
            return self._json({"error": "Chưa chọn ngân hàng"}, 400)
        skip_weekend = one("skipWeekend") == "1"
        opts = {
            "quote": "first" if one("quote") == "first" else "latest",
            "gold": one("gold", "1") == "1",
            "brcd": "".join(ch for ch in one("brcd", "1000") if ch.isalnum()) or "1000",
            "cache": one("cache", "1") == "1",
        }

        days = []
        d = start
        while d <= end:
            if not (skip_weekend and d.weekday() >= 5):
                days.append(d)
            d += timedelta(days=1)
        if len(days) > MAX_DAYS:
            return self._json({"error": f"Tối đa {MAX_DAYS} ngày mỗi lần"}, 400)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        tasks = [(b, d) for d in days for b in banks]
        stop = threading.Event()
        t0 = time.time()

        def work(bank, d):
            if stop.is_set():
                return bank, d, None, "cancelled"
            last_err = None
            for attempt in range(3):
                try:
                    return bank, d, scrapers.fetch(bank, d, opts), None
                except Exception as e:  # noqa: BLE001
                    last_err = e
                    if stop.is_set():
                        break
                    time.sleep(0.6 * (attempt + 1))
            return bank, d, None, str(last_err)

        try:
            self._sse(
                {
                    "type": "start",
                    "total": len(tasks),
                    "days": [x.isoformat() for x in days],
                    "banks": banks,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                }
            )
            done = 0
            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                futs = [pool.submit(work, b, d) for b, d in tasks]
                try:
                    for f in as_completed(futs):
                        bank, d, res, err = f.result()
                        done += 1
                        ev = {
                            "type": "item",
                            "bank": bank,
                            "date": d.isoformat(),
                            "done": done,
                            "total": len(tasks),
                            "elapsed": round(time.time() - t0, 2),
                        }
                        if err:
                            ev.update(status="error", error=err)
                        else:
                            empty = not res["fx"] and not res["gold"]
                            ev.update(
                                status="empty" if empty else "ok",
                                cached=res.get("cached", False),
                                quote=res.get("quote"),
                                fx=res["fx"],
                                gold=res["gold"],
                            )
                        self._sse(ev)
                except ClientGone:
                    stop.set()
                    for f in futs:
                        f.cancel()
                    return
            self._sse({"type": "done", "elapsed": round(time.time() - t0, 2)})
        except ClientGone:
            stop.set()

    # ------------------------------------------------------------- export --
    def _export(self, payload):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        wb.remove(wb.active)
        head_fill = PatternFill("solid", fgColor="0F172A")
        head_font = Font(bold=True, color="FFFFFF")

        for sheet in payload.get("sheets", []):
            ws = wb.create_sheet(str(sheet.get("name", "Sheet"))[:31])
            cols = sheet.get("columns", [])
            ws.append([c["label"] for c in cols])
            for cell in ws[1]:
                cell.fill = head_fill
                cell.font = head_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
            for row in sheet.get("rows", []):
                ws.append([row.get(c["key"]) for c in cols])
            for i, c in enumerate(cols, start=1):
                letter = get_column_letter(i)
                ws.column_dimensions[letter].width = c.get("width", 14)
                if c.get("num"):
                    for cell in ws[letter][1:]:
                        cell.number_format = "#,##0.00"
            ws.freeze_panes = "A2"
            if ws.max_row > 1:
                ws.auto_filter.ref = ws.dimensions

        if not wb.sheetnames:
            wb.create_sheet("Trong")
        buf = io.BytesIO()
        wb.save(buf)
        data = buf.getvalue()
        fname = payload.get("filename") or "ty_gia.xlsx"
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    port = PORT
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
    srv = ThreadingHTTPServer((HOST, port), Handler)
    srv.daemon_threads = True
    url = f"http://{HOST}:{port}"
    print(f"\n  ✦ FX Harvest đang chạy tại {url}\n  (Ctrl+C để dừng)\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nĐã dừng.")


if __name__ == "__main__":
    main()
