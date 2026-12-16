"""FX Harvest – máy chủ cục bộ tra cứu tỷ giá 9 ngân hàng & xuất sổ Excel.

Chạy:  python3 fx_app/server.py   rồi mở http://127.0.0.1:8765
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
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    from . import scrapers  # noqa: E402
except ImportError:
    sys.path.insert(0, str(Path(__file__).parent))
    import scrapers  # noqa: E402


def _app_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = Path(sys._MEIPASS) / "fx_app"
        if bundled.exists():
            return bundled
    return Path(__file__).parent


STATIC = _app_dir() / "static"
HOST, PORT = "127.0.0.1", 8765
MAX_DAYS = 800
WORKERS = 4
FORMULA_ROWS = 1000
SMALL_RATE_CURS = {"JPY", "KRW", "THB", "TWD", "LAK", "KHR", "IDR", "PHP", "INR", "RUB"}
CUR_ORDER = ["USD", "EUR", "AUD", "JPY", "GBP", "SGD", "CHF", "HKD", "CAD", "THB", "KRW", "CNY", "NZD", "TWD"]


def _safe_sheet(name: str) -> str:
    cleaned = "".join(ch for ch in str(name) if ch not in "[]:*?/\\")
    return cleaned[:31] or "Sheet"


class ClientGone(Exception):
    pass


def _cur_rank(code: str) -> tuple[int, str]:
    c = (code or "").upper()
    return (CUR_ORDER.index(c) if c in CUR_ORDER else 999, c)


class Handler(BaseHTTPRequestHandler):
    server_version = "FXHarvest/2.0"

    def log_message(self, fmt, *args):
        if sys.stderr is not None:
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
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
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
        if u.path == "/api/banks":
            return self._json([{"id": k, **v} for k, v in scrapers.BANKS.items()])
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
        banks = [b for b in one("banks", "vcb").split(",") if b in scrapers.BANKS]
        if not banks:
            return self._json({"error": "Chưa chọn ngân hàng"}, 400)
        skip_weekend = one("skipWeekend") == "1"
        opts = {
            "quote": "first" if one("quote") == "first" else "latest",
            "gold": one("gold", "0") == "1",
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
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        tasks = [(b, d) for d in days for b in banks]
        multi_task = len(tasks) > 1
        stop = threading.Event()
        t0 = time.time()

        def work(bank, d):
            if stop.is_set():
                return bank, d, None, "cancelled"
            last_err = None
            for attempt in range(3):
                try:
                    res = scrapers.fetch(bank, d, opts)
                    if multi_task and not res.get("cached"):
                        time.sleep(0.28)
                    return bank, d, res, None
                except scrapers.BankBlockedError as e:
                    return bank, d, None, str(e)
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
        if payload.get("mode") == "accounting":
            data, fname = self._build_accounting_workbook(payload)
        else:
            data, fname = self._build_generic_workbook(payload)
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _build_generic_workbook(self, payload):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        wb.remove(wb.active)
        head_fill = PatternFill("solid", fgColor="0F1E36")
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
        return buf.getvalue(), (payload.get("filename") or "ty_gia.xlsx")

    def _build_accounting_workbook(self, payload):
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        rows = payload.get("rows") or []
        start = payload.get("start") or ""
        end = payload.get("end") or ""

        # Danh sách ngân hàng theo đúng thứ tự người dùng chọn
        raw_banks = payload.get("banks")
        banks = []
        if isinstance(raw_banks, list) and raw_banks:
            for b in raw_banks:
                if isinstance(b, dict):
                    bid = str(b.get("id") or "").lower()
                    meta = scrapers.BANKS.get(bid, {})
                    short = (b.get("short") or meta.get("short") or bid).upper()
                    name = b.get("name") or meta.get("name") or short
                    if short:
                        banks.append({"id": bid or short.lower(), "short": short, "name": name})
                elif isinstance(b, str) and b:
                    bid = b.lower()
                    meta = scrapers.BANKS.get(bid, {})
                    short = (meta.get("short") or b).upper()
                    banks.append({"id": bid, "short": short, "name": meta.get("name") or short})
        else:
            short = (payload.get("bankShort") or "BANK").upper()
            bid = str(payload.get("bank") or short).lower()
            name = payload.get("bankName") or scrapers.BANKS.get(bid, {}).get("name") or short
            banks.append({"id": bid, "short": short, "name": name})

        # Danh sách ngoại tệ theo đúng thứ tự người dùng chọn
        raw_curs = payload.get("currencies")
        currencies = []
        if isinstance(raw_curs, list) and raw_curs:
            for c in raw_curs:
                ccy = str(c or "").strip().upper()
                if ccy and ccy not in currencies:
                    currencies.append(ccy)
        else:
            ccy = str(payload.get("currency") or "USD").strip().upper()
            currencies.append(ccy)

        # Chỉ giữ dòng chính duy nhất theo (bank_short, date, code)
        primary_map: dict[tuple[str, str, str], dict] = {}
        for r in rows:
            b_short = (r.get("bank") or "").strip().upper()
            d_str = r.get("date") or ""
            c_code = (r.get("code") or "").strip().upper()
            if not b_short or not d_str or not c_code:
                continue
            k = (b_short, d_str, c_code)
            if k not in primary_map:
                primary_map[k] = r

        wb = Workbook()
        wb.remove(wb.active)

        navy_fill = PatternFill("solid", fgColor="0F1E36")
        zebra_fill = PatternFill("solid", fgColor="F8FAFC")
        open_fill = PatternFill("solid", fgColor="EFF6FF")
        summary_fill = PatternFill("solid", fgColor="F1F5F9")
        highlight_fill = PatternFill("solid", fgColor="FEF9C3")

        head_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        body_font = Font(name="Calibri", size=10, color="0F172A")
        red_bold_font = Font(name="Calibri", size=10, bold=True, color="C00000")
        bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
        thin_side = Side(style="thin", color="CBD5E1")
        cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

        fmt_fcy = '_-* #,##0.00_-;\\-* #,##0.00_-;_-* "-"??_-;_-@_-'
        fmt_vnd = '_(* #,##0_);_(* (#,##0);_(* "-"_);_(@_)'
        fmt_rate_2d = "#,##0.00"
        fmt_date = "dd/mm/yyyy"

        multi_bank = len(banks) > 1
        used_names: set[str] = set()

        def unique_sheet(base_name: str) -> str:
            cand = _safe_sheet(base_name)
            if cand not in used_names:
                used_names.add(cand)
                return cand
            n = 2
            while True:
                suffix = f"_{n}"
                alt = _safe_sheet(cand[: 31 - len(suffix)] + suffix)
                if alt not in used_names:
                    used_names.add(alt)
                    return alt
                n += 1

        rate_cols = [
            ("Ngày", 13),
            ("Ngân hàng", 16),
            ("Mã ngoại tệ", 12),
            ("Tên ngoại tệ", 24),
            ("Lần công bố", 13),
            ("Mua chuyển khoản", 18),
            ("Bán chuyển khoản", 18),
            ("Tỷ giá TB", 16),
            ("Mua tiền mặt", 15),
            ("Bán tiền mặt", 15),
            ("Thời gian cập nhật", 22),
        ]

        ledger_cols = [
            ("Ngày hạch toán", 14),
            ("Ngày chứng từ", 14),
            ("Số chứng từ", 14),
            ("Diễn giải", 30),
            ("TK đối ứng", 12),
            ("Nợ ngoại tệ (Thu ngoại tệ)", 20),
            ("Có ngoại tệ (Chi ngoại tệ)", 20),
            ("LŨY KẾ", 18),
            ("Tỷ giá TB", 15),
            ("ER", 15),
            ("Nợ nguyên tệ (Thu nguyên tệ)", 21),
            ("Có nguyên tệ (Chi nguyên tệ)", 21),
            ("LŨY KẾ", 20),
        ]

        for bank in banks:
            b_short = bank["short"]
            b_name = bank["name"]
            for ccy in currencies:
                if multi_bank:
                    rate_name = unique_sheet(f"{b_short}_{ccy}_TG")
                    ledger_name = unique_sheet(f"112_{b_short}_{ccy}")
                else:
                    rate_name = unique_sheet(f"{ccy}_TyGia")
                    ledger_name = unique_sheet(f"112_{ccy}")

                # 1. Detailed Exchange-Rate Sheet ---------------------------
                ws_rate = wb.create_sheet(rate_name)
                ws_rate.views.sheetView[0].showGridLines = True
                for col_i, (lbl, width) in enumerate(rate_cols, start=1):
                    cell = ws_rate.cell(1, col_i, lbl)
                    cell.fill = navy_fill
                    cell.font = head_font
                    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                    cell.border = cell_border
                    ws_rate.column_dimensions[get_column_letter(col_i)].width = width
                ws_rate.row_dimensions[1].height = 28

                pair_rows = sorted(
                    (
                        r
                        for (bs, _, code), r in primary_map.items()
                        if bs == b_short and code == ccy
                    ),
                    key=lambda x: x.get("date", ""),
                )

                max_rate_val = 0.0
                for idx, r in enumerate(pair_rows, start=2):
                    d_str = r.get("date", "")
                    d_obj = datetime.strptime(d_str, "%Y-%m-%d").date()
                    tb = r.get("transfer_buy")
                    ts = r.get("transfer_sell")
                    cb = r.get("cash_buy")
                    cs = r.get("cash_sell")
                    for val in (tb, ts, cb, cs):
                        if isinstance(val, (int, float)) and val > max_rate_val:
                            max_rate_val = float(val)

                    row_vals = [
                        d_obj,
                        b_name,
                        ccy,
                        r.get("name") or ccy,
                        r.get("quote_no") if r.get("quote_no") is not None else "",
                        tb,
                        ts,
                        f'=IF(AND(ISNUMBER(F{idx}),ISNUMBER(G{idx})),(F{idx}+G{idx})/2,"")',
                        cb,
                        cs,
                        r.get("quote_time") or "",
                    ]
                    ws_rate.append(row_vals)
                    for col_i in range(1, len(rate_cols) + 1):
                        c = ws_rate.cell(idx, col_i)
                        c.font = body_font
                        c.border = cell_border
                        if idx % 2 == 1:
                            c.fill = zebra_fill
                        if col_i == 1:
                            c.number_format = fmt_date
                            c.alignment = Alignment(horizontal="center", vertical="center")
                        elif col_i in (2, 3, 5):
                            c.alignment = Alignment(horizontal="center", vertical="center")
                        elif col_i in (6, 7, 8, 9, 10):
                            c.number_format = fmt_rate_2d
                            c.alignment = Alignment(horizontal="right", vertical="center")

                last_rate_row = max(2, len(pair_rows) + 1)
                ws_rate.freeze_panes = "A2"
                ws_rate.auto_filter.ref = f"A1:K{last_rate_row}"

                # 2. 112 Ledger Sheet (Moving Weighted-Average ER) ----------
                ws_led = wb.create_sheet(ledger_name)
                ws_led.views.sheetView[0].showGridLines = True
                rate_fmt = fmt_rate_2d if (ccy in SMALL_RATE_CURS or (0 < max_rate_val < 1000)) else fmt_vnd

                for col_i, (lbl, width) in enumerate(ledger_cols, start=1):
                    cell = ws_led.cell(1, col_i, lbl)
                    cell.fill = navy_fill
                    cell.font = head_font
                    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                    cell.border = cell_border
                    ws_led.column_dimensions[get_column_letter(col_i)].width = width
                ws_led.row_dimensions[1].height = 30

                # Rows 2-4: Fixed Summary Block (red bold labels)
                ws_led.cell(2, 4, "Số dư đầu kỳ")
                ws_led.cell(2, 6, 0)
                ws_led.cell(2, 8, "=$F$2")
                ws_led.cell(2, 11, 0)
                ws_led.cell(2, 13, "=$K$2")

                ws_led.cell(3, 4, "Phát sinh")
                ws_led.cell(3, 6, "=SUM(F5:F1004)")
                ws_led.cell(3, 7, "=SUM(G5:G1004)")
                ws_led.cell(3, 11, "=SUM(K5:K1004)")
                ws_led.cell(3, 12, "=SUM(L5:L1004)")

                ws_led.cell(4, 4, "Số dư cuối kỳ")
                ws_led.cell(4, 6, "=F2+F3-G3")
                ws_led.cell(4, 11, "=K2+K3-L3")

                for sr in (2, 3, 4):
                    for col_i in range(1, len(ledger_cols) + 1):
                        c = ws_led.cell(sr, col_i)
                        c.border = cell_border
                        c.fill = open_fill if (sr == 2 and col_i in (6, 11)) else summary_fill
                        c.font = red_bold_font if col_i == 4 else bold_font
                        if col_i in (6, 7, 8):
                            c.number_format = fmt_fcy
                        elif col_i in (9, 10):
                            c.number_format = rate_fmt
                        elif col_i in (11, 12, 13):
                            c.number_format = fmt_vnd

                rate_ref_h = f"'{rate_name}'!$H$2:$H${last_rate_row}"
                rate_ref_a = f"'{rate_name}'!$A$2:$A${last_rate_row}"

                # Rows 5-1004: 1,000 Blank Transaction Input Rows with Live Formulas
                for r in range(5, 5 + FORMULA_ROWS):
                    ws_led.cell(r, 1).number_format = fmt_date
                    ws_led.cell(r, 2).number_format = fmt_date
                    ws_led.cell(r, 3).alignment = Alignment(horizontal="center", vertical="center")
                    ws_led.cell(r, 5).alignment = Alignment(horizontal="center", vertical="center")

                    ws_led.cell(r, 9, f'=IF(A{r}="","",IFERROR(INDEX({rate_ref_h},MATCH(INT(A{r}),{rate_ref_a},0)),""))')
                    ws_led.cell(r, 11, f"=IF(N(F{r})=0,0,N(I{r})*F{r})")
                    ws_led.cell(r, 12, f"=IF(N(G{r})=0,0,G{r}*N(J{r}))")

                    if r == 5:
                        ws_led.cell(r, 8, "=H2+N(F5)-N(G5)")
                        ws_led.cell(r, 10, "=IFERROR((N(K5)+M2)/(N(F5)+H2),0)")
                        ws_led.cell(r, 13, "=M2+N(K5)-N(L5)")
                    else:
                        ws_led.cell(r, 8, f"=H{r-1}+N(F{r})-N(G{r})")
                        ws_led.cell(r, 10, f"=IF(AND(N(F{r})>0,H{r}<>0),(M{r-1}+N(K{r}))/H{r},J{r-1})")
                        ws_led.cell(r, 13, f"=M{r-1}+N(K{r})-N(L{r})")

                    for col_i in range(1, len(ledger_cols) + 1):
                        c = ws_led.cell(r, col_i)
                        c.font = body_font
                        c.border = cell_border
                        if (r == 5 and col_i >= 8) or (r == 6 and col_i == 10):
                            c.fill = highlight_fill
                        if col_i in (6, 7, 8):
                            c.number_format = fmt_fcy
                        elif col_i in (9, 10):
                            c.number_format = rate_fmt
                        elif col_i in (11, 12, 13):
                            c.number_format = fmt_vnd

                ws_led.freeze_panes = "I2"

        if not wb.sheetnames:
            wb.create_sheet("Trong")

        buf = io.BytesIO()
        wb.save(buf)
        s_tag = start.replace("-", "")
        e_tag = end.replace("-", "")
        bank_tag = "-".join(b["short"] for b in banks)[:24]
        ccy_tag = "-".join(currencies)[:24]
        fname = f"So_112_{bank_tag}_{ccy_tag}_{s_tag}_{e_tag}.xlsx"
        return buf.getvalue(), fname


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
