"""FX Harvest – máy chủ cục bộ tra cứu tỷ giá 9 ngân hàng & xuất sổ Excel.

Chạy:  python3 fx_app/server.py   rồi mở http://127.0.0.1:8765
"""
from __future__ import annotations

import base64
import gzip
import html as html_lib
import io
import json
import mimetypes
import os
import platform as py_platform
import re
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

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


def _load_version() -> str:
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "version.json")
    candidates.append(Path(__file__).resolve().parent.parent / "version.json")
    for p in candidates:
        try:
            if p.is_file():
                v = str(json.loads(p.read_text("utf-8")).get("version") or "").strip()
                if v:
                    return v
        except Exception:
            pass
    return "1.4.0"


APP_VERSION = _load_version()
STATIC = _app_dir() / "static"
HOST, PORT = "127.0.0.1", 8765
MAX_DAYS = 800
WORKERS = 8
FORMULA_ROWS = 1000
SMALL_RATE_CURS = {"JPY", "KRW", "THB", "TWD", "LAK", "KHR", "IDR", "PHP", "INR", "RUB"}
CUR_ORDER = ["USD", "EUR", "AUD", "JPY", "GBP", "SGD", "CHF", "HKD", "CAD", "THB", "KRW", "CNY", "NZD", "TWD"]

DEFAULT_SUPPORT_EMAIL = ""
MAX_FEEDBACK_IMAGE_BYTES = 5 * 1024 * 1024
MAX_FEEDBACK_BODY_BYTES = 8 * 1024 * 1024
ALLOWED_IMAGE_MIMES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_DATA_URL_RE = re.compile(r"^data:([a-zA-Z0-9/+.-]+);base64,([A-Za-z0-9+/=\r\n]+)$")
_SAFE_DRAFT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.eml$")


def _feedback_config_path() -> Path:
    return scrapers.CACHE_DIR.parent / "feedback_config.json"


def _feedback_drafts_dir() -> Path:
    d = scrapers.CACHE_DIR / "feedback_drafts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _external_config_candidates() -> list[Path]:
    out: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_path = Path(sys.executable).resolve()
        out.append(exe_path.parent / "config.json")
        for parent in exe_path.parents:
            if parent.suffix.lower() == ".app":
                out.append(parent / "Contents" / "Resources" / "config.json")
                out.append(parent.parent / "config.json")
                break
    else:
        out.append(Path(__file__).resolve().parent.parent / "config.json")
        out.append(Path.cwd() / "config.json")
    deduped: list[Path] = []
    seen: set[str] = set()
    for p in out:
        key = str(p)
        if key not in seen:
            seen.add(key)
            deduped.append(p)
    return deduped


def _load_feedback_config() -> dict:
    cfg = {"support_email": DEFAULT_SUPPORT_EMAIL, "teams_webhook_url": ""}
    candidates = [_feedback_config_path(), *_external_config_candidates()]
    for p in candidates:
        try:
            if p.is_file():
                data = json.loads(p.read_text("utf-8"))
                if isinstance(data, dict):
                    em = str(data.get("support_email") or "").strip()
                    wh = str(data.get("teams_webhook_url") or "").strip()
                    if em:
                        cfg["support_email"] = em
                    if wh:
                        cfg["teams_webhook_url"] = wh
        except Exception:
            pass
    return cfg


def _save_feedback_config(support_email: str, teams_webhook_url: str) -> dict:
    cur = _load_feedback_config()
    em = support_email.strip()
    wh = teams_webhook_url.strip()
    if wh == "__KEEP__":
        wh = cur["teams_webhook_url"]
    if wh and not wh.lower().startswith("https://"):
        raise ValueError("Teams Webhook URL phải bắt đầu bằng https://")
    new_cfg = {"support_email": em, "teams_webhook_url": wh}
    p = _feedback_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(new_cfg, ensure_ascii=False, indent=2), "utf-8")
    return new_cfg


def _mask_webhook(url: str) -> str:
    if not url:
        return ""
    u = urlparse(url)
    host = u.netloc or ""
    tail = url[-8:] if len(url) > 12 else ""
    return f"https://{host}/…{tail}" if host else "https://…"


def _prune_old_drafts(drafts_dir: Path, keep: int = 15) -> None:
    try:
        files = sorted(
            (p for p in drafts_dir.iterdir() if p.is_file() and p.suffix.lower() in (".eml", ".png", ".jpg", ".webp", ".gif")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[keep:]:
            try:
                old.unlink()
            except OSError:
                pass
    except Exception:
        pass


def _parse_feedback_payload(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Dữ liệu không hợp lệ.")
    kind = "idea" if payload.get("kind") == "idea" else "bug"
    sender = str(payload.get("sender") or "").strip()[:120]
    message = str(payload.get("message") or "").strip()[:4000]
    raw_ctx = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    context = {
        "version": str(raw_ctx.get("version") or APP_VERSION),
        "platform": str(raw_ctx.get("platform") or f"{py_platform.system()} {py_platform.release()}"),
        "banks": str(raw_ctx.get("banks") or "—")[:300],
        "currencies": str(raw_ctx.get("currencies") or "—")[:200],
        "start": str(raw_ctx.get("start") or ""),
        "end": str(raw_ctx.get("end") or ""),
        "lastError": str(raw_ctx.get("lastError") or "")[:600],
        "timestamp": str(raw_ctx.get("timestamp") or datetime.now().strftime("%d/%m/%Y %H:%M:%S")),
    }

    img_bytes = None
    img_mime = ""
    img_name = ""
    thumb_url = ""
    raw_img = payload.get("image")
    if isinstance(raw_img, dict) and raw_img.get("dataUrl"):
        data_url = str(raw_img["dataUrl"]).strip()
        m = _DATA_URL_RE.match(data_url)
        if not m:
            raise ValueError("Định dạng ảnh không hợp lệ.")
        img_mime = m.group(1).lower()
        if img_mime == "image/jpg":
            img_mime = "image/jpeg"
        if img_mime not in ALLOWED_IMAGE_MIMES:
            raise ValueError("Chỉ hỗ trợ ảnh PNG, JPG, WebP hoặc GIF.")
        try:
            img_bytes = base64.b64decode(m.group(2), validate=False)
        except Exception as exc:
            raise ValueError("Không đọc được dữ liệu ảnh đính kèm.") from exc
        if len(img_bytes) > MAX_FEEDBACK_IMAGE_BYTES:
            raise OverflowError(
                f"Ảnh đính kèm vượt quá giới hạn 5 MB ({len(img_bytes) / (1024 * 1024):.2f} MB)."
            )
        ext = ALLOWED_IMAGE_MIMES[img_mime]
        safe_base = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw_img.get("name") or f"anh-bao-loi{ext}")).strip("._")
        if not safe_base:
            safe_base = "anh-bao-loi"
        if not safe_base.lower().endswith(ext):
            safe_base = Path(safe_base).stem[:60] + ext
        img_name = safe_base[:80]

        cand_thumb = str(raw_img.get("thumbDataUrl") or "").strip()
        if cand_thumb.startswith("data:image/jpeg;base64,") and len(cand_thumb) < 24000:
            thumb_url = cand_thumb

    if not message and img_bytes is None:
        raise ValueError("Vui lòng nhập nội dung mô tả hoặc đính kèm ảnh chụp màn hình.")

    return {
        "kind": kind,
        "kind_label": "Báo lỗi" if kind == "bug" else "Đóng góp ý kiến",
        "sender": sender,
        "message": message or "(Người dùng gửi ảnh chụp màn hình minh họa bên dưới)",
        "has_custom_message": bool(message),
        "context": context,
        "img_bytes": img_bytes,
        "img_mime": img_mime,
        "img_name": img_name,
        "thumb_url": thumb_url,
    }


def _build_teams_card_payload(parsed: dict, include_image: bool = True) -> dict:
    ctx = parsed["context"]
    period = f"{ctx['start']} → {ctx['end']}" if ctx["start"] else "—"
    facts = [
        {"title": "Phiên bản", "value": f"v{ctx['version']}"},
        {"title": "Hệ điều hành", "value": ctx["platform"]},
        {"title": "Ngân hàng", "value": ctx["banks"]},
        {"title": "Ngoại tệ", "value": ctx["currencies"]},
        {"title": "Kỳ dữ liệu", "value": period},
        {"title": "Thời điểm", "value": ctx["timestamp"]},
    ]
    if parsed["sender"]:
        facts.insert(0, {"title": "Người gửi", "value": parsed["sender"]})
    if ctx["lastError"]:
        facts.append({"title": "Lỗi gần nhất", "value": ctx["lastError"]})
    if parsed["img_bytes"] is not None:
        size_mb = len(parsed["img_bytes"]) / (1024 * 1024)
        facts.append({"title": "Ảnh đính kèm", "value": f"{parsed['img_name']} ({size_mb:.2f} MB)"})

    body = [
        {
            "type": "TextBlock",
            "text": f"[FX Harvest v{ctx['version']}] {parsed['kind_label']}",
            "weight": "Bolder",
            "size": "Medium",
            "color": "Attention" if parsed["kind"] == "bug" else "Accent",
            "wrap": True,
        },
        {
            "type": "TextBlock",
            "text": parsed["message"],
            "wrap": True,
            "spacing": "Small",
        },
    ]
    if include_image and parsed["thumb_url"]:
        body.append(
            {
                "type": "Image",
                "url": parsed["thumb_url"],
                "size": "Large",
                "spacing": "Medium",
            }
        )
    body.append({"type": "FactSet", "facts": facts, "spacing": "Medium"})

    card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
    }
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": card,
            }
        ],
    }


def _safe_sheet(name: str) -> str:
    cleaned = "".join(ch for ch in str(name) if ch not in "[]:*?/\\")
    return cleaned[:31] or "Sheet"


def _excel_sheet_ref(name: str) -> str:
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
        return name
    return "'" + name.replace("'", "''") + "'"


def _sheet_ccy_token(ccy: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", str(ccy or "").strip().upper()).strip("_") or "FX"


class ClientGone(Exception):
    pass


def _cur_rank(code: str) -> tuple[int, str]:
    c = (code or "").upper()
    return (CUR_ORDER.index(c) if c in CUR_ORDER else 999, c)


class Handler(BaseHTTPRequestHandler):
    server_version = "FXHarvest/1.4"

    def log_message(self, fmt, *args):
        if sys.stderr is not None:
            sys.stderr.write("· %s\n" % (fmt % args))

    # ------------------------------------------------------------ helpers --
    def _send_bytes(self, body: bytes, ctype: str, status: int = 200, cache_control: str | None = None):
        accept_enc = (self.headers.get("Accept-Encoding") or "").lower()
        compressible = len(body) > 512 and ctype.startswith(
            ("text/", "application/json", "application/javascript")
        )
        use_gzip = compressible and "gzip" in accept_enc
        if use_gzip:
            body = gzip.compress(body, compresslevel=5)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status)

    def _static(self, rel: str):
        path = (STATIC / rel).resolve()
        if not str(path).startswith(str(STATIC.resolve())) or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        cc = "public, max-age=3600" if ("v=" in self.path and rel != "index.html") else "no-store, no-cache, must-revalidate"
        self._send_bytes(data, ctype, status=200, cache_control=cc)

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
        if u.path == "/api/feedback/config":
            cfg = _load_feedback_config()
            return self._json(
                {
                    "support_email": cfg["support_email"],
                    "has_teams_webhook": bool(cfg["teams_webhook_url"]),
                    "teams_webhook_masked": _mask_webhook(cfg["teams_webhook_url"]),
                }
            )
        if u.path.startswith("/api/feedback/draft/"):
            fname = u.path[len("/api/feedback/draft/"):]
            if not _SAFE_DRAFT_NAME_RE.match(fname):
                self.send_error(400)
                return
            fpath = (_feedback_drafts_dir() / fname).resolve()
            if not str(fpath).startswith(str(_feedback_drafts_dir().resolve())) or not fpath.is_file():
                self.send_error(404)
                return
            data = fpath.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "message/rfc822")
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/api/scrape":
            return self._scrape(parse_qs(u.query))
        if u.path == "/api/health":
            return self._json(
                {
                    "ok": True,
                    "app": "fx-harvest",
                    "version": APP_VERSION,
                    "pid": os.getpid(),
                    "today": date.today().isoformat(),
                }
            )
        self.send_error(404)

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_FEEDBACK_BODY_BYTES:
            return self._json(
                {"error": "Dữ liệu gửi lên vượt quá giới hạn cho phép (ảnh tối đa 5 MB)."},
                413,
            )
        raw = self.rfile.read(length) if length else b"{}"
        if u.path == "/api/export":
            return self._export(json.loads(raw or b"{}"))
        if u.path == "/api/feedback/config":
            try:
                body = json.loads(raw or b"{}")
                cfg = _save_feedback_config(
                    str(body.get("support_email") or ""),
                    str(body.get("teams_webhook_url") or ""),
                )
                return self._json(
                    {
                        "ok": True,
                        "support_email": cfg["support_email"],
                        "has_teams_webhook": bool(cfg["teams_webhook_url"]),
                        "teams_webhook_masked": _mask_webhook(cfg["teams_webhook_url"]),
                    }
                )
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
        if u.path == "/api/feedback/outlook":
            return self._feedback_outlook(json.loads(raw or b"{}"))
        if u.path == "/api/feedback/teams":
            return self._feedback_teams(json.loads(raw or b"{}"))
        if u.path == "/api/cache/clear":
            return self._json({"removed": scrapers.clear_cache()})
        if u.path == "/api/shutdown":
            if self.client_address[0] in ("127.0.0.1", "::1"):
                self._json({"ok": True, "shutting_down": True, "version": APP_VERSION})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self.send_error(403)
            return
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
        bank_locks = {b: threading.Lock() for b in banks}
        bank_last_ts = {b: 0.0 for b in banks}
        stop = threading.Event()
        t0 = time.time()

        def work(bank, d):
            if stop.is_set():
                return bank, d, None, "cancelled"
            import requests as _req

            last_err = None
            for attempt in range(3):
                try:
                    res = scrapers.fetch(bank, d, opts)
                    if multi_task and not res.get("cached"):
                        with bank_locks[bank]:
                            now = time.monotonic()
                            gap = now - bank_last_ts[bank]
                            if gap < 0.12:
                                time.sleep(0.12 - gap)
                            bank_last_ts[bank] = time.monotonic()
                    return bank, d, res, None
                except scrapers.BankBlockedError as e:
                    return bank, d, None, str(e)
                except _req.exceptions.ConnectionError as e:
                    last_err = e
                    if stop.is_set() or attempt >= 1:
                        break
                    time.sleep(0.25 * (attempt + 1))
                except Exception as e:  # noqa: BLE001
                    last_err = e
                    if stop.is_set():
                        break
                    time.sleep(0.25 * (attempt + 1))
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

        mau_ctx = None

        for bank in banks:
            b_short = bank["short"]
            b_name = bank["name"]
            for ccy in currencies:
                ccy_tok = _sheet_ccy_token(ccy)
                base_ccy = ccy.split("(", 1)[0].strip().upper()
                if multi_bank:
                    rate_name = unique_sheet(f"{b_short}_{ccy_tok}_TG")
                    ledger_name = unique_sheet(f"112_{b_short}_{ccy_tok}")
                else:
                    rate_name = unique_sheet(f"{ccy_tok}_TyGia")
                    ledger_name = unique_sheet(f"112_{ccy_tok}")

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
                for r in pair_rows:
                    for val in (
                        r.get("transfer_buy"),
                        r.get("transfer_sell"),
                        r.get("cash_buy"),
                        r.get("cash_sell"),
                    ):
                        if isinstance(val, (int, float)) and val > max_rate_val:
                            max_rate_val = float(val)

                is_small_rate = (base_ccy in SMALL_RATE_CURS) or (0 < max_rate_val < 1000)
                round_digits = 2 if is_small_rate else 0

                for idx, r in enumerate(pair_rows, start=2):
                    d_str = r.get("date", "")
                    d_obj = datetime.strptime(d_str, "%Y-%m-%d").date()
                    tb = r.get("transfer_buy")
                    ts = r.get("transfer_sell")
                    cb = r.get("cash_buy")
                    cs = r.get("cash_sell")

                    if tb is not None or ts is not None:
                        avg_formula = f"=IFERROR(ROUND(AVERAGE(F{idx}:G{idx}),{round_digits}),0)"
                    elif cb is not None or cs is not None:
                        avg_formula = f"=IFERROR(ROUND(AVERAGE(I{idx}:J{idx}),{round_digits}),0)"
                    else:
                        avg_formula = f"=IFERROR(ROUND(AVERAGE(F{idx}:G{idx}),{round_digits}),0)"

                    row_vals = [
                        d_obj,
                        b_name,
                        ccy,
                        r.get("name") or ccy,
                        r.get("quote_no") if r.get("quote_no") is not None else "",
                        tb,
                        ts,
                        avg_formula,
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
                rate_fmt = fmt_rate_2d if is_small_rate else fmt_vnd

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
                ws_led.cell(2, 10, "=IFERROR(M2/H2,0)")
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

                sref = _excel_sheet_ref(rate_name)
                rate_ref_h = f"{sref}!$H$2:$H${last_rate_row}"
                rate_ref_a = f"{sref}!$A$2:$A${last_rate_row}"

                # Rows 5-1004: 1,000 Blank Transaction Input Rows with Live Formulas
                for r in range(5, 5 + FORMULA_ROWS):
                    ws_led.cell(r, 1).number_format = fmt_date
                    ws_led.cell(r, 2).number_format = fmt_date
                    ws_led.cell(r, 3).alignment = Alignment(horizontal="center", vertical="center")
                    ws_led.cell(r, 5).alignment = Alignment(horizontal="center", vertical="center")

                    ws_led.cell(
                        r,
                        9,
                        f'=IF(A{r}="","",IFERROR(ROUND(INDEX({rate_ref_h},MATCH(INT(A{r}),{rate_ref_a},0)),{round_digits}),""))',
                    )
                    ws_led.cell(r, 10, f"=IFERROR(M{r}/H{r},0)")
                    ws_led.cell(r, 11, f"=IF(N(F{r})=0,0,N(I{r})*F{r})")

                    if r == 5:
                        ws_led.cell(r, 8, "=H2+N(F5)-N(G5)")
                        ws_led.cell(r, 12, "=IF(N(G5)=0,0,G5*N(J2))")
                        ws_led.cell(r, 13, "=ROUND(M2+N(K5)-N(L5),0)")
                    else:
                        ws_led.cell(r, 8, f"=H{r-1}+N(F{r})-N(G{r})")
                        ws_led.cell(r, 12, f"=IF(N(G{r})=0,0,G{r}*N(J{r-1}))")
                        ws_led.cell(r, 13, f"=ROUND(M{r-1}+N(K{r})-N(L{r}),0)")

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

                if mau_ctx is None or (not mau_ctx["pair_rows"] and pair_rows):
                    mau_ctx = {
                        "rate_name": rate_name,
                        "ledger_name": ledger_name,
                        "ccy": ccy,
                        "pair_rows": pair_rows,
                        "last_rate_row": last_rate_row,
                        "max_rate_val": max_rate_val,
                        "start": start,
                        "end": end,
                    }

        if mau_ctx is not None:
            self._populate_mau_sheet(wb, unique_sheet("Mẫu"), mau_ctx)

        if not wb.sheetnames:
            wb.create_sheet("Trong")

        buf = io.BytesIO()
        wb.save(buf)
        s_tag = start.replace("-", "")
        e_tag = end.replace("-", "")
        bank_tag = "-".join(b["short"] for b in banks)[:24]
        ccy_tag = "-".join(_sheet_ccy_token(c) for c in currencies)[:24]
        fname = f"So_112_{bank_tag}_{ccy_tag}_{s_tag}_{e_tag}.xlsx"
        return buf.getvalue(), fname

    def _populate_mau_sheet(self, wb, sheet_name: str, ctx: dict):
        from openpyxl.formatting.rule import CellIsRule
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

        ws = wb.create_sheet(sheet_name)
        ws.views.sheetView[0].showGridLines = True

        rate_name: str = ctx["rate_name"]
        ledger_name: str = ctx["ledger_name"]
        ccy: str = ctx["ccy"]
        pair_rows: list[dict] = ctx["pair_rows"]
        last_rate_row: int = ctx["last_rate_row"]
        max_rate_val: float = ctx["max_rate_val"]
        sref = _excel_sheet_ref(rate_name)

        fmt_fcy = '_-* #,##0.00_-;\\-* #,##0.00_-;_-* "-"??_-;_-@_-'
        fmt_vnd = '_(* #,##0_);_(* (#,##0);_(* "-"_);_(@_)'
        fmt_rate_2d = "#,##0.00"
        fmt_date = "dd/mm/yyyy"
        base_ccy = ccy.split("(", 1)[0].strip().upper()
        is_small_rate = (base_ccy in SMALL_RATE_CURS) or (0 < max_rate_val < 1000)
        round_digits = 2 if is_small_rate else 0
        er_fmt = fmt_rate_2d if is_small_rate else fmt_vnd

        # Column widths (exact spec A..Q)
        col_widths = {
            "A": 13, "B": 13, "C": 11, "D": 32, "E": 10,
            "F": 15, "G": 15, "H": 15, "I": 13, "J": 14,
            "K": 18, "L": 18, "M": 19, "N": 3,
            "O": 15, "P": 27, "Q": 58,
        }
        for col_letter, width in col_widths.items():
            ws.column_dimensions[col_letter].width = width

        # Fills, fonts & borders
        fill_h_info = PatternFill("solid", fgColor="1F4E78")
        fill_h_fcy = PatternFill("solid", fgColor="2B5B84")
        fill_h_rate = PatternFill("solid", fgColor="375623")
        fill_h_vnd = PatternFill("solid", fgColor="595959")

        fill_input_blue = PatternFill("solid", fgColor="DBEAFE")
        fill_sum_purple = PatternFill("solid", fgColor="EDE9FE")
        fill_row5_yellow = PatternFill("solid", fgColor="FEF08A")
        fill_row6_green = PatternFill("solid", fgColor="DCFCE7")
        fill_warn_red = PatternFill("solid", fgColor="FEE2E2")
        fill_paste_tint = PatternFill("solid", fgColor="F8FAFC")

        fill_guide_title = PatternFill("solid", fgColor="334155")
        fill_guide_sec = PatternFill("solid", fgColor="E2E8F0")

        font_head = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        font_body = Font(name="Calibri", size=10, color="111827")
        font_sum_lbl = Font(name="Calibri", size=10, bold=True, color="B91C1C")
        font_sum_val = Font(name="Calibri", size=10, bold=True, color="111827")
        font_input_blue = Font(name="Calibri", size=10, bold=True, color="1E3A8A")
        font_row5 = Font(name="Calibri", size=10, bold=True, color="92400E")
        font_row6 = Font(name="Calibri", size=10, bold=True, color="166534")
        font_warn_red = Font(name="Calibri", size=10, bold=True, color="B91C1C")

        font_guide_title = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        font_guide_sec = Font(name="Calibri", size=10, bold=True, color="0F172A")
        font_guide_key = Font(name="Calibri", size=10, bold=True, color="1E293B")
        font_guide_name = Font(name="Calibri", size=10, bold=True, color="0F172A")
        font_guide_desc = Font(name="Calibri", size=10, color="334155")

        side_grid = Side(style="thin", color="D0D7DE")
        side_blue = Side(style="medium", color="1D4ED8")
        side_orange = Side(style="thin", color="D97706")
        side_green = Side(style="thin", color="15803D")

        border_grid = Border(left=side_grid, right=side_grid, top=side_grid, bottom=side_grid)
        border_blue = Border(left=side_blue, right=side_blue, top=side_blue, bottom=side_blue)
        border_orange = Border(left=side_orange, right=side_orange, top=side_orange, bottom=side_orange)
        border_green = Border(left=side_green, right=side_green, top=side_green, bottom=side_green)

        align_center_wrap = Alignment(horizontal="center", vertical="center", wrap_text=True)
        align_center = Alignment(horizontal="center", vertical="center")
        align_left_wrap = Alignment(horizontal="left", vertical="center", wrap_text=True)

        # 1. Row 1 Headers (A1:M1)
        headers = [
            ("Ngày hạch toán", fill_h_info),
            ("Ngày chứng từ", fill_h_info),
            ("Số chứng từ", fill_h_info),
            ("Diễn giải", fill_h_info),
            ("TK đối ứng", fill_h_info),
            ("Nợ ngoại tệ\n(Thu ngoại tệ)", fill_h_fcy),
            ("Có ngoại tệ\n(Chi ngoại tệ)", fill_h_fcy),
            ("LŨY KẾ\n(Ngoại tệ)", fill_h_fcy),
            ("Tỷ giá TB\n(Tự động)", fill_h_rate),
            ("ER\n(Tỷ giá BQGQ)", fill_h_rate),
            ("Nợ nguyên tệ\n(Thu quy đổi VND)", fill_h_vnd),
            ("Có nguyên tệ\n(Chi quy đổi VND)", fill_h_vnd),
            ("LŨY KẾ\n(VND)", fill_h_vnd),
        ]
        ws.row_dimensions[1].height = 38
        for col_i, (label, h_fill) in enumerate(headers, start=1):
            c = ws.cell(1, col_i, label)
            c.fill = h_fill
            c.font = font_head
            c.alignment = align_center_wrap
            c.border = border_grid

        # 2. Rows 2-4 Summary Block (100% coordinate-aligned with 112_{CCY})
        open_fcy = 50.0
        open_vnd = 1304000.0
        if base_ccy != "USD" and pair_rows:
            r0 = pair_rows[0]
            tb0, ts0 = r0.get("transfer_buy"), r0.get("transfer_sell")
            avg0 = (
                (float(tb0) + float(ts0)) / 2.0
                if isinstance(tb0, (int, float)) and isinstance(ts0, (int, float))
                else float(tb0 or ts0 or 0.0)
            )
            if avg0 > 0:
                open_vnd = float(round(open_fcy * avg0))

        ws.cell(2, 4, "Số dư đầu kỳ")
        ws.cell(2, 6, open_fcy)
        ws.cell(2, 8, "=$F$2")
        ws.cell(2, 10, "=IFERROR(M2/H2,0)")
        ws.cell(2, 11, open_vnd)
        ws.cell(2, 13, "=$K$2")

        ws.cell(3, 4, "Phát sinh")
        ws.cell(3, 6, "=SUM(F5:F1004)")
        ws.cell(3, 7, "=SUM(G5:G1004)")
        ws.cell(3, 11, "=SUM(K5:K1004)")
        ws.cell(3, 12, "=SUM(L5:L1004)")

        ws.cell(4, 4, "Số dư cuối kỳ")
        ws.cell(4, 6, "=F2+F3-G3")
        ws.cell(4, 11, "=K2+K3-L3")

        sum_purple_coords = {
            (2, 8), (2, 10), (2, 13),
            (3, 6), (3, 7), (3, 11), (3, 12),
            (4, 6), (4, 11),
        }
        input_blue_coords = {(2, 6), (2, 11)}

        for sr in (2, 3, 4):
            ws.row_dimensions[sr].height = 22
            for col_i in range(1, 14):
                c = ws.cell(sr, col_i)
                if (sr, col_i) in input_blue_coords:
                    c.fill = fill_input_blue
                    c.font = font_input_blue
                    c.border = border_blue
                elif (sr, col_i) in sum_purple_coords:
                    c.fill = fill_sum_purple
                    c.font = font_sum_val
                    c.border = border_grid
                elif col_i == 4:
                    c.font = font_sum_lbl
                    c.border = border_grid
                else:
                    c.font = font_body
                    c.border = border_grid

                if col_i in (6, 7, 8):
                    c.number_format = fmt_fcy
                elif col_i == 9:
                    c.number_format = fmt_rate_2d
                elif col_i == 10:
                    c.number_format = er_fmt
                elif col_i in (11, 12, 13):
                    c.number_format = fmt_vnd

        # 3. Dynamic Sample Transactions (from actual dates in {rateSheetName})
        actual_dates: list[date] = []
        for r in pair_rows:
            d_str = r.get("date") or ""
            if d_str:
                try:
                    actual_dates.append(datetime.strptime(d_str, "%Y-%m-%d").date())
                except ValueError:
                    pass
        if not actual_dates:
            fallback_d = date.today()
            for candidate in (ctx.get("start"), ctx.get("end")):
                if candidate:
                    try:
                        fallback_d = datetime.strptime(str(candidate), "%Y-%m-%d").date()
                        break
                    except ValueError:
                        pass
            actual_dates = [fallback_d]

        def pick_date(frac: float) -> date:
            idx = min(len(actual_dates) - 1, max(0, round((len(actual_dates) - 1) * frac)))
            return actual_dates[idx]

        d0 = pick_date(0.0)
        d1 = pick_date(0.18)
        d2 = pick_date(0.45)
        d3 = pick_date(0.75)
        d4 = pick_date(1.0)

        # 14 realistic transactions covering: Thu KH 131, Chi phí/NCC 331 & 6427,
        # Bán hết ngoại tệ về 0 (1121), và Thu lại đợt mới + Bán một phần cuối kỳ
        sample_txs = [
            (d0, d0, "BC-001", "Thu tiền khách hàng thanh toán HĐ xuất khẩu đợt 1", 131, 3381.00, 0.0),
            (d0, d0, "BN-001", "Phí ngân hàng nhận tiền chuyển khoản quốc tế", 331, 0.0, 5.00),
            (d0, d0, "BN-002", "Thuế GTGT phí dịch vụ ngân hàng quốc tế", 331, 0.0, 0.50),
            (d0, d0, "BN-003", "Phí xử lý chứng từ thanh toán ngoại tệ", 6427, 0.0, 3.00),
            (d1, d1, "BN-004", "Bán toàn bộ ngoại tệ chuyển sang TK VND (số dư về 0)", 1121, 0.0, 3422.50),
            (d2, d2, "BC-002", "Thu tiền khách hàng nước ngoài thanh toán đợt 2", 131, 1123.00, 0.0),
            (d2, d2, "BN-005", "Phí ngân hàng báo Có ngoại tệ đợt 2", 331, 0.0, 5.00),
            (d2, d2, "BN-006", "Thuế GTGT phí báo Có ngoại tệ", 331, 0.0, 0.50),
            (d2, d2, "BN-007", "Phí duy trì tài khoản ngoại tệ định kỳ", 6427, 0.0, 1.00),
            (d3, d3, "BC-003", "Thu tiền khách hàng thanh toán lô hàng đợt 3", 131, 2450.00, 0.0),
            (d3, d3, "BN-008", "Thanh toán công nợ nhà cung cấp dịch vụ nước ngoài", 331, 0.0, 510.00),
            (d3, d3, "BN-009", "Phí điện SWIFT chuyển tiền thanh toán NCC", 6427, 0.0, 6.50),
            (d4, d4, "BN-010", "Bán ngoại tệ chuyển sang TK thanh toán VND cuối kỳ", 1121, 0.0, 2900.00),
            (d4, d4, "BN-011", "Phí sao kê & đối chiếu sổ phụ ngoại tệ cuối kỳ", 6427, 0.0, 10.00),
        ]

        # 4. Rows 5-1004 Formulas + Sample Values
        rate_range_h = f"{sref}!$H$2:$H${last_rate_row}"
        rate_range_a = f"{sref}!$A$2:$A${last_rate_row}"

        for r in range(5, 5 + FORMULA_ROWS):
            tx_idx = r - 5
            if tx_idx < len(sample_txs):
                dt_post, dt_doc, doc_no, desc, tk, f_in, g_out = sample_txs[tx_idx]
                ws.cell(r, 1, dt_post)
                ws.cell(r, 2, dt_doc)
                ws.cell(r, 3, doc_no)
                ws.cell(r, 4, desc)
                ws.cell(r, 5, tk)
                ws.cell(r, 6, f_in)
                ws.cell(r, 7, g_out)

            ws.cell(
                r,
                9,
                f'=IF(A{r}="","",IFERROR(ROUND(INDEX({rate_range_h},MATCH(INT(A{r}),{rate_range_a},0)),{round_digits}),'
                f'IFERROR(ROUND(INDEX({rate_range_h},MATCH(INT(A{r}),{rate_range_a},1)),{round_digits}),"Chưa có TG")))',
            )
            ws.cell(r, 10, f'=IF(AND(A{r}="",F{r}="",G{r}=""),"",IFERROR(M{r}/H{r},0))')
            ws.cell(r, 11, f'=IF(AND(A{r}="",F{r}="",G{r}=""),"",IF(N(F{r})=0,0,N(I{r})*F{r}))')

            if r == 5:
                ws.cell(r, 8, '=IF(AND(A5="",F5="",G5=""),"",H2+N(F5)-N(G5))')
                ws.cell(r, 12, '=IF(AND(A5="",F5="",G5=""),"",IF(N(G5)=0,0,G5*N(J2)))')
                ws.cell(r, 13, '=IF(AND(A5="",F5="",G5=""),"",ROUND(M2+N(K5)-N(L5),0))')
            else:
                ws.cell(r, 8, f'=IF(AND(A{r}="",F{r}="",G{r}=""),"",H{r-1}+N(F{r})-N(G{r}))')
                ws.cell(r, 12, f'=IF(AND(A{r}="",F{r}="",G{r}=""),"",IF(N(G{r})=0,0,G{r}*N(J{r-1})))')
                ws.cell(r, 13, f'=IF(AND(A{r}="",F{r}="",G{r}=""),"",ROUND(M{r-1}+N(K{r})-N(L{r}),0))')

            for col_i in range(1, 14):
                c = ws.cell(r, col_i)
                if r == 5 and col_i >= 8:
                    c.fill = fill_row5_yellow
                    c.font = font_row5
                    c.border = border_orange
                elif r == 6 and col_i >= 8:
                    c.fill = fill_row6_green
                    c.font = font_row6
                    c.border = border_green
                else:
                    c.font = font_body
                    c.border = border_grid

                if col_i in (1, 2):
                    c.number_format = fmt_date
                    c.alignment = align_center
                elif col_i in (3, 5):
                    c.alignment = align_center
                elif col_i in (6, 7, 8):
                    c.number_format = fmt_fcy
                elif col_i in (9, 10):
                    c.number_format = er_fmt
                elif col_i in (11, 12, 13):
                    c.number_format = fmt_vnd

        ws.row_dimensions[5].height = 22
        ws.row_dimensions[6].height = 22

        # Conditional formatting for "Chưa có TG" on I5:I1004
        ws.conditional_formatting.add(
            f"I5:I{4 + FORMULA_ROWS}",
            CellIsRule(
                operator="equal",
                formula=['"Chưa có TG"'],
                stopIfTrue=True,
                fill=PatternFill("solid", start_color="FEE2E2", end_color="FEE2E2"),
                font=font_warn_red,
            ),
        )

        # 5. Mapping Guide Panel at O1:Q31 (4 sections, exact 31 rows)
        ws.merge_cells("O1:Q1")
        for col_i in (15, 16, 17):
            tc = ws.cell(1, col_i)
            tc.fill = fill_guide_title
            tc.font = font_guide_title
            tc.alignment = align_center_wrap
            tc.border = border_grid
        ws.cell(1, 15, "HƯỚNG DẪN MAPPING")

        guide_rows: list[dict] = [
            {"section": "1. QUY TRÌNH THỰC HIỆN (4 BƯỚC)"},
            {
                "o": "Bước 1",
                "p": f"Mở sheet '{ledger_name}'",
                "q": "Sheet làm việc đã thiết lập sẵn 1.000 dòng công thức (dòng 5 → 1004). Sheet 'Mẫu' dùng để đối chiếu cách hạch toán.",
            },
            {
                "o": "Bước 2",
                "p": "Nhập Số dư đầu kỳ (F2, K2)",
                "q": "Nhập Số dư đầu kỳ Ngoại tệ tại ô F2 và VND tại ô K2 (2 ô màu xanh dương). Giữ nguyên công thức tự động tại H2, J2, M2.",
            },
            {
                "o": "Bước 3",
                "p": "Dán dữ liệu vào A5:G...",
                "q": "Sao chép 7 cột (A → G) từ sổ chi tiết 1122 và dán giá trị (Paste Values: Ctrl+Shift+V / Cmd+Shift+V) bắt đầu từ dòng 5.",
            },
            {
                "o": "Bước 4",
                "p": "Đối chiếu số liệu kiểm tra",
                "q": "Kiểm tra: (1) Cột I hiển thị đầy đủ tỷ giá; (2) Ô F4 khớp lũy kế cột H dòng cuối và sao kê; (3) Ô K4 khớp lũy kế cột M dòng cuối.",
            },
            {"section": "2. QUY ƯỚC MÀU SẮC TRÊN SỔ"},
            {
                "o": "Xanh dương",
                "p": "Ô nhập Số dư đầu kỳ (F2, K2)",
                "q": "Vùng nhập liệu Số dư đầu kỳ (F2: Ngoại tệ, K2: VND).",
                "swatch": (fill_input_blue, font_input_blue, border_blue),
            },
            {
                "o": "Tím nhạt",
                "p": "Chỉ tiêu tổng hợp (Dòng 2–4)",
                "q": "Công thức tự động tính Số dư & tỷ giá đầu kỳ (H2, J2, M2), Phát sinh (F3, G3, K3, L3) và Số dư cuối kỳ (F4, K4).",
                "swatch": (fill_sum_purple, font_sum_val, border_grid),
            },
            {
                "o": "Vàng (viền cam)",
                "p": "Dòng công thức đầu (H5:M5)",
                "q": "Liên kết trực tiếp với Số dư & tỷ giá đầu kỳ dòng 2 (H2, J2, M2) — không sao chép công thức dòng 5 xuống các dòng dưới.",
                "swatch": (fill_row5_yellow, font_row5, border_orange),
            },
            {
                "o": "Xanh lá",
                "p": "Dòng công thức lặp (H6:M6)",
                "q": "Công thức chuẩn nối lũy kế dòng liền trước — khi phát sinh trên 1.000 dòng, sao chép tiếp từ dòng 6 hoặc dòng cuối.",
                "swatch": (fill_row6_green, font_row6, border_green),
            },
            {
                "o": "Đỏ nhạt",
                "p": "Cảnh báo 'Chưa có TG'",
                "q": f"Ngày tại cột A chưa đúng định dạng Date hoặc nằm ngoài phạm vi ngày của sheet '{rate_name}'.",
                "swatch": (fill_warn_red, font_warn_red, border_grid),
            },
            {"section": "3. CẤU TRÚC DỮ LIỆU & CÔNG THỨC (CỘT A → M)"},
            {
                "o": "Cột A",
                "p": "Ngày hạch toán [Dữ liệu]",
                "q": "Khóa tra cứu tỷ giá; bắt buộc định dạng Ngày Excel (dd/mm/yyyy), không để định dạng văn bản (Text).",
            },
            {
                "o": "Cột B",
                "p": "Ngày chứng từ [Dữ liệu]",
                "q": "Ngày ghi trên giấy báo Có, giấy báo Nợ hoặc sao kê ngân hàng.",
            },
            {
                "o": "Cột C",
                "p": "Số chứng từ [Dữ liệu]",
                "q": "Số hiệu chứng từ hoặc mã tham chiếu giao dịch để đối chiếu hồ sơ.",
            },
            {
                "o": "Cột D",
                "p": "Diễn giải [Dữ liệu]",
                "q": "Nội dung nghiệp vụ kinh tế phát sinh (thu tiền khách hàng, thanh toán nhà cung cấp, phí ngân hàng, bán ngoại tệ...).",
            },
            {
                "o": "Cột E",
                "p": "TK đối ứng [Dữ liệu]",
                "q": "Tài khoản kế toán đối ứng (131: phải thu KH, 331: phải trả NCC, 6427: phí dịch vụ NH, 1121: tiền gửi VND).",
            },
            {
                "o": "Cột F",
                "p": "Nợ ngoại tệ — Thu [Dữ liệu]",
                "q": "Giá trị ngoại tệ thu vào tài khoản (để 0 hoặc bỏ trống đối với nghiệp vụ chi).",
            },
            {
                "o": "Cột G",
                "p": "Có ngoại tệ — Chi [Dữ liệu]",
                "q": "Giá trị ngoại tệ chi ra khỏi tài khoản (để 0 hoặc bỏ trống đối với nghiệp vụ thu).",
            },
            {
                "o": "Cột H",
                "p": "Lũy kế Ngoại tệ [Công thức]",
                "q": "Số dư ngoại tệ sau từng nghiệp vụ = Lũy kế dòng trước + Phát sinh Nợ (F) - Phát sinh Có (G).",
            },
            {
                "o": "Cột I",
                "p": "Tỷ giá TB [Tự động]",
                "q": f"Tự động tra cứu tỷ giá trung bình làm tròn tại cột H sheet '{rate_name}' theo ngày cột A (lùi ngày làm việc gần nhất nếu trùng ngày nghỉ).",
            },
            {
                "o": "Cột J",
                "p": "ER — Tỷ giá BQGQ [Công thức]",
                "q": "Tỷ giá bình quân gia quyền sau từng nghiệp vụ = IFERROR(Lũy kế VND (M) / Lũy kế Ngoại tệ (H), 0); tự động về 0 khi tất toán hết số dư.",
            },
            {
                "o": "Cột K",
                "p": "Nợ nguyên tệ — Thu VND [Công thức]",
                "q": "Giá trị quy đổi VND chiều thu = Nợ ngoại tệ (F) × Tỷ giá trung bình ngày giao dịch (I).",
            },
            {
                "o": "Cột L",
                "p": "Có nguyên tệ — Chi VND [Công thức]",
                "q": "Giá trị quy đổi VND chiều chi = Có ngoại tệ (G) × Tỷ giá bình quân ER dòng liền trước (dòng 5 nhân J2; từ dòng 6 nhân J dòng trước).",
            },
            {
                "o": "Cột M",
                "p": "Lũy kế VND [Công thức]",
                "q": "Số dư quy đổi VND làm tròn đồng = ROUND(Lũy kế VND dòng trước + Phát sinh Nợ VND (K) - Phát sinh Có VND (L), 0).",
            },
            {"section": "4. LƯU Ý KIỂM SOÁT SAI SÓT"},
            {
                "o": "Lưu ý 1",
                "p": "Cột I báo 'Chưa có TG'",
                "q": f"Kiểm tra định dạng Ngày Excel tại cột A (loại bỏ ký tự nháy đơn đầu ô nếu có) và phạm vi ngày của sheet '{rate_name}'.",
            },
            {
                "o": "Lưu ý 2",
                "p": "Sao chép mở rộng dòng công thức",
                "q": "Không kéo công thức từ dòng 5 (màu vàng). Khi cần mở rộng trên 1.000 dòng, chỉ sao chép tiếp từ dòng 6 (xanh lá) hoặc dòng cuối.",
            },
            {
                "o": "Lưu ý 3",
                "p": "Vị trí nhập Số dư đầu kỳ VND",
                "q": f"Trên sheet '{ledger_name}', Số dư đầu kỳ VND nhập tại ô K2; giữ nguyên công thức =$K$2 tại ô M2 để tổng hợp đúng tại K4.",
            },
            {
                "o": "Lưu ý 4",
                "p": "Bảo toàn định dạng khi dán",
                "q": "Luôn sử dụng Paste Values (Ctrl+Shift+V / Cmd+Shift+V) khi dán dữ liệu vào A5:G... để giữ nguyên khung bảng và định dạng ngày.",
            },
        ]

        for offset, item in enumerate(guide_rows, start=2):
            if "section" in item:
                ws.merge_cells(f"O{offset}:Q{offset}")
                for col_i in (15, 16, 17):
                    sc = ws.cell(offset, col_i)
                    sc.fill = fill_guide_sec
                    sc.font = font_guide_sec
                    sc.alignment = align_left_wrap
                    sc.border = border_grid
                ws.cell(offset, 15, item["section"])
                if offset >= 7:
                    ws.row_dimensions[offset].height = 22
            else:
                co = ws.cell(offset, 15, item["o"])
                cp = ws.cell(offset, 16, item["p"])
                cq = ws.cell(offset, 17, item["q"])

                if "swatch" in item:
                    sw_fill, sw_font, sw_border = item["swatch"]
                    co.fill = sw_fill
                    co.font = sw_font
                    co.border = sw_border
                else:
                    co.fill = fill_paste_tint
                    co.font = font_guide_key
                    co.border = border_grid
                co.alignment = align_center_wrap

                cp.font = font_guide_name
                cp.alignment = align_left_wrap
                cp.border = border_grid

                cq.font = font_guide_desc
                cq.alignment = align_left_wrap
                cq.border = border_grid

                if offset >= 7:
                    ws.row_dimensions[offset].height = 34 if len(item["q"]) > 115 else 26

        ws.freeze_panes = "F5"

    # ----------------------------------------------------------- feedback --
    def _feedback_outlook(self, payload: dict):
        try:
            parsed = _parse_feedback_payload(payload)
        except OverflowError as e:
            return self._json({"error": str(e)}, 413)
        except ValueError as e:
            return self._json({"error": str(e)}, 400)

        cfg = _load_feedback_config()
        ctx = parsed["context"]
        period = f"{ctx['start']} → {ctx['end']}" if ctx["start"] else "—"
        snippet = re.sub(r"\s+", " ", parsed["message"])[:48].strip()
        if len(parsed["message"]) > 48:
            snippet += "…"
        subject = f"[FX Harvest v{ctx['version']}] {parsed['kind_label']} — {snippet}"

        msg = EmailMessage()
        msg["Subject"] = subject
        if cfg["support_email"]:
            msg["To"] = cfg["support_email"]
        msg["X-Unsent"] = "1"

        plain_lines = [
            f"[FX Harvest v{ctx['version']}] {parsed['kind_label']}",
            "",
            f"Người gửi: {parsed['sender'] or '(Không ghi tên)'}",
            "",
            "Nội dung:",
            parsed["message"],
            "",
            "--- Thông tin hệ thống tự động ---",
            f"Phiên bản: v{ctx['version']}",
            f"Hệ điều hành: {ctx['platform']}",
            f"Ngân hàng: {ctx['banks']}",
            f"Ngoại tệ: {ctx['currencies']}",
            f"Kỳ dữ liệu: {period}",
            f"Thời điểm: {ctx['timestamp']}",
        ]
        if ctx["lastError"]:
            plain_lines.append(f"Lỗi gần nhất: {ctx['lastError']}")
        if parsed["img_bytes"] is not None:
            size_mb = len(parsed["img_bytes"]) / (1024 * 1024)
            plain_lines.append(f"Ảnh đính kèm: {parsed['img_name']} ({size_mb:.2f} MB)")
        msg.set_content("\n".join(plain_lines))

        badge_bg = "#fee2e2" if parsed["kind"] == "bug" else "#dbeafe"
        badge_fg = "#991b1b" if parsed["kind"] == "bug" else "#1e40af"
        img_block = ""
        if parsed["img_bytes"] is not None:
            img_block = (
                '<div style="margin:16px 0">'
                '<div style="font-size:12px;font-weight:600;color:#475569;margin-bottom:6px">Ảnh chụp màn hình đính kèm:</div>'
                '<img src="cid:feedback_img" alt="Ảnh minh họa" '
                'style="max-width:680px;width:100%;height:auto;border:1px solid #cbd5e1;border-radius:8px;display:block" />'
                '</div>'
            )
        err_row = ""
        if ctx["lastError"]:
            err_row = (
                '<tr><td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600;color:#991b1b;background:#fef2f2">Lỗi gần nhất</td>'
                f'<td style="padding:6px 10px;border:1px solid #e2e8f0;color:#991b1b">{html_lib.escape(ctx["lastError"])}</td></tr>'
            )
        html_msg = html_lib.escape(parsed["message"]).replace("\n", "<br>")
        html_body = (
            '<!doctype html><html><body style="font-family:Segoe UI,Arial,sans-serif;color:#0f172a;line-height:1.5;max-width:720px">'
            f'<div style="display:inline-block;padding:4px 10px;border-radius:999px;background:{badge_bg};color:{badge_fg};font-size:12px;font-weight:700">'
            f'{html_lib.escape(parsed["kind_label"].upper())}</div>'
            f'<h2 style="margin:10px 0 6px;font-size:17px">FX Harvest v{html_lib.escape(ctx["version"])}</h2>'
            f'<div style="font-size:13px;color:#475569;margin-bottom:14px">Người gửi: <b>{html_lib.escape(parsed["sender"] or "Không ghi tên")}</b> · {html_lib.escape(ctx["timestamp"])}</div>'
            f'<div style="padding:14px 16px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;font-size:14px">{html_msg}</div>'
            f'{img_block}'
            '<table style="width:100%;border-collapse:collapse;margin-top:16px;font-size:12.5px">'
            f'<tr><td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600;width:150px;background:#f1f5f9">Phiên bản</td><td style="padding:6px 10px;border:1px solid #e2e8f0">v{html_lib.escape(ctx["version"])}</td></tr>'
            f'<tr><td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600;background:#f1f5f9">Hệ điều hành</td><td style="padding:6px 10px;border:1px solid #e2e8f0">{html_lib.escape(ctx["platform"])}</td></tr>'
            f'<tr><td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600;background:#f1f5f9">Ngân hàng</td><td style="padding:6px 10px;border:1px solid #e2e8f0">{html_lib.escape(ctx["banks"])}</td></tr>'
            f'<tr><td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600;background:#f1f5f9">Ngoại tệ</td><td style="padding:6px 10px;border:1px solid #e2e8f0">{html_lib.escape(ctx["currencies"])}</td></tr>'
            f'<tr><td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600;background:#f1f5f9">Kỳ dữ liệu</td><td style="padding:6px 10px;border:1px solid #e2e8f0">{html_lib.escape(period)}</td></tr>'
            f'{err_row}'
            '</table></body></html>'
        )
        msg.add_alternative(html_body, subtype="html")

        if parsed["img_bytes"] is not None:
            maintype, subtype = parsed["img_mime"].split("/", 1)
            html_part = msg.get_body(preferencelist=("html",))
            html_part.add_related(
                parsed["img_bytes"],
                maintype=maintype,
                subtype=subtype,
                cid="<feedback_img>",
                filename=parsed["img_name"],
            )
            msg.add_attachment(
                parsed["img_bytes"],
                maintype=maintype,
                subtype=subtype,
                filename=parsed["img_name"],
            )

        drafts_dir = _feedback_drafts_dir()
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = f"FXHarvest_{parsed['kind']}_{ts_tag}.eml"
        eml_path = drafts_dir / fname
        eml_path.write_bytes(bytes(msg))
        _prune_old_drafts(drafts_dir, keep=15)

        opened = False
        if not payload.get("noOpen"):
            try:
                if sys.platform == "darwin":
                    outlook_app = Path("/Applications/Microsoft Outlook.app")
                    cmd = (
                        ["open", "-a", str(outlook_app), str(eml_path)]
                        if outlook_app.exists()
                        else ["open", str(eml_path)]
                    )
                    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    opened = True
                elif sys.platform == "win32":
                    os.startfile(str(eml_path))  # type: ignore[attr-defined]
                    opened = True
            except Exception:
                opened = False

        return self._json(
            {
                "ok": True,
                "opened": opened,
                "filename": fname,
                "downloadUrl": f"/api/feedback/draft/{fname}",
                "hasImage": parsed["img_bytes"] is not None,
            }
        )

    def _feedback_teams(self, payload: dict):
        try:
            parsed = _parse_feedback_payload(payload)
        except OverflowError as e:
            return self._json({"error": str(e)}, 413)
        except ValueError as e:
            return self._json({"error": str(e)}, 400)

        cfg = _load_feedback_config()
        ctx = parsed["context"]
        period = f"{ctx['start']} → {ctx['end']}" if ctx["start"] else "—"
        webhook_url = cfg["teams_webhook_url"]

        if webhook_url:
            import requests

            card_payload = _build_teams_card_payload(parsed, include_image=bool(parsed["thumb_url"]))
            try:
                resp = requests.post(webhook_url, json=card_payload, timeout=12)
                if resp.status_code in (400, 413) and parsed["thumb_url"]:
                    card_payload = _build_teams_card_payload(parsed, include_image=False)
                    resp = requests.post(webhook_url, json=card_payload, timeout=12)
                if resp.status_code < 400:
                    return self._json({"ok": True, "mode": "webhook"})
                return self._json(
                    {"error": f"Microsoft Teams từ chối yêu cầu (HTTP {resp.status_code}). Kiểm tra lại Webhook URL."},
                    502,
                )
            except Exception as e:
                return self._json({"error": f"Không gửi được qua Teams Webhook: {e}"}, 502)

        # Zero-config fallback: Teams 1:1 / New Chat deep link
        lines = [
            f"[FX Harvest v{ctx['version']}] {parsed['kind_label']}",
        ]
        if parsed["sender"]:
            lines.append(f"Người gửi: {parsed['sender']}")
        lines.append(parsed["message"])
        lines.append(
            f"Ngữ cảnh: {ctx['banks']} | {ctx['currencies']} | {period} | {ctx['platform']}"
        )
        if ctx["lastError"]:
            lines.append(f"Lỗi gần nhất: {ctx['lastError']}")
        if parsed["img_bytes"] is not None:
            size_mb = len(parsed["img_bytes"]) / (1024 * 1024)
            lines.append(f"[Ảnh đính kèm ({size_mb:.2f} MB) đã được sao chép — nhấn Ctrl+V / ⌘V vào khung chat để dán]")
            drafts_dir = _feedback_drafts_dir()
            ext = ALLOWED_IMAGE_MIMES.get(parsed["img_mime"], ".png")
            img_save = drafts_dir / f"FXHarvest_img_{datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}"
            img_save.write_bytes(parsed["img_bytes"])
            _prune_old_drafts(drafts_dir, keep=15)

        params = {
            "topicName": f"FX Harvest v{ctx['version']} - {parsed['kind_label']}",
            "message": "\n".join(lines)[:1400],
        }
        if cfg["support_email"]:
            params["users"] = cfg["support_email"]
        teams_url = "https://teams.microsoft.com/l/chat/0/0?" + urlencode(params)
        return self._json(
            {
                "ok": True,
                "mode": "deeplink",
                "teamsUrl": teams_url,
                "hasImage": parsed["img_bytes"] is not None,
            }
        )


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
