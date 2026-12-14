"""Bộ cào tỷ giá cho Vietcombank & Eximbank.

Mọi ngân hàng được chuẩn hoá về cùng một schema dòng:
    bank, date (YYYY-MM-DD), code, name, variant,
    cash_buy, transfer_buy, transfer_sell, cash_sell,
    quote_no, quote_time
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import date, datetime
from pathlib import Path

import requests

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
TIMEOUT = 20
CACHE_DIR = Path(__file__).parent / ".cache"
CACHE_DIR.mkdir(exist_ok=True)

_local = threading.local()


def _session() -> requests.Session:
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Accept": "application/json"})
        _local.session = s
    return s


def _num(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", "")
    if s in ("", "-", "0", "0.0", "0.00", "0.0000"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _clean(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s).strip()


# ----------------------------------------------------------------- cache ----
def _cache_get(key: str):
    p = CACHE_DIR / f"{key}.json"
    if p.exists():
        try:
            return json.loads(p.read_text("utf-8"))
        except Exception:
            return None
    return None


def _cache_put(key: str, value) -> None:
    p = CACHE_DIR / f"{key}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), "utf-8")
    os.replace(tmp, p)


def _cacheable(d: date) -> bool:
    # Chỉ cache những ngày đã qua (dữ liệu đã chốt)
    return d < date.today()


def clear_cache() -> int:
    n = 0
    for p in CACHE_DIR.glob("*.json"):
        p.unlink(missing_ok=True)
        n += 1
    return n


# ------------------------------------------------------------ vietcombank ----
VCB_URL = "https://www.vietcombank.com.vn/api/exchangerates"


def fetch_vcb(d: date, use_cache: bool = True) -> dict:
    key = f"vcb_{d.isoformat()}"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["cached"] = True
            return hit

    r = _session().get(
        VCB_URL,
        params={"date": d.isoformat()},
        headers={"Referer": "https://www.vietcombank.com.vn/"},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    payload = r.json()
    rows = []
    updated = payload.get("UpdatedDate") or ""
    if updated.startswith("0001"):
        updated = ""
    for it in payload.get("Data") or []:
        rows.append(
            {
                "bank": "VCB",
                "date": d.isoformat(),
                "code": (it.get("currencyCode") or "").strip(),
                "name": (it.get("currencyName") or "").strip().title(),
                "variant": "",
                "cash_buy": _num(it.get("cash")),
                "transfer_buy": _num(it.get("transfer")),
                "transfer_sell": _num(it.get("sell")),
                "cash_sell": _num(it.get("sell")),
                "quote_no": None,
                "quote_time": updated,
            }
        )
    result = {"fx": rows, "gold": [], "quote": None, "cached": False}
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


# --------------------------------------------------------------- eximbank ----
EXIM_BASE = "https://eximbank.com.vn/api/front/v1"


def _exim_get(endpoint: str, params: dict):
    r = _session().get(
        f"{EXIM_BASE}/{endpoint}",
        params=params,
        headers={"Referer": "https://eximbank.com.vn/"},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        return []


def _exim_counts(endpoint: str, day: str, brcd: str) -> list[int]:
    data = _exim_get(endpoint, {"strNoticeday": day, "strBRCD": brcd})
    out = []
    if isinstance(data, list):
        for it in data:
            if isinstance(it, dict):
                v = it.get("QUOTECNT")
                if v is not None and str(v).isdigit():
                    out.append(int(v))
    return sorted(set(out))


def _exim_rows(items, d: date, kind: str) -> list[dict]:
    rows = []
    if not isinstance(items, list):
        return rows
    for it in items:
        if not isinstance(it, dict):
            continue
        name_vn = _clean(it.get("Cur_NameVN"))
        rows.append(
            {
                "bank": "EXIM",
                "date": d.isoformat(),
                "code": (it.get("CCYCD") or "").strip(),
                "name": name_vn,
                "variant": _clean(it.get("Cur_Type")) if kind == "fx" else "",
                "seq": int(it.get("CCYCDSEQ") or 0),
                "cash_buy": _num(it.get("CSHBUYRT")),
                "transfer_buy": _num(it.get("TTBUYRT")),
                "transfer_sell": _num(it.get("TTSELLRT")),
                "cash_sell": _num(it.get("CSHSELLRT")),
                "quote_no": int(it["QUOTECNT"]) if str(it.get("QUOTECNT", "")).isdigit() else None,
                "quote_time": it.get("QUOTETM") or "",
            }
        )
    rows.sort(key=lambda r: r["seq"])
    return rows


def fetch_exim(
    d: date,
    quote: str = "latest",
    gold: bool = True,
    brcd: str = "1000",
    use_cache: bool = True,
) -> dict:
    key = f"exim_{d.isoformat()}_{quote}_{int(gold)}_{brcd}"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["cached"] = True
            return hit

    day = d.strftime("%Y%m%d")
    fx_rows, gold_rows = [], []
    fx_cnt = gold_cnt = None

    counts = _exim_counts("quote-count-list", day, brcd)
    if counts:
        fx_cnt = counts[-1] if quote == "latest" else counts[0]
        fx = _exim_get(
            "exchange-rate",
            {"strNoticeday": day, "strBRCD": brcd, "strQuoteCNT": fx_cnt},
        )
        fx_rows = _exim_rows(fx, d, "fx")

    if gold:
        gcounts = _exim_counts("quote-count-gold-list", day, brcd)
        if gcounts:
            gold_cnt = gcounts[-1] if quote == "latest" else gcounts[0]
            g = _exim_get(
                "gold-rate",
                {"strNoticeday": day, "strBRCD": brcd, "strQuoteCNT": gold_cnt},
            )
            gold_rows = _exim_rows(g, d, "gold")

    result = {
        "fx": fx_rows,
        "gold": gold_rows,
        "quote": {"fx": fx_cnt, "fx_total": len(counts), "gold": gold_cnt},
        "cached": False,
    }
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


BANKS = {
    "vcb": {"name": "Vietcombank", "short": "VCB"},
    "exim": {"name": "Eximbank", "short": "EXIM"},
}


def fetch(bank: str, d: date, opts: dict) -> dict:
    if bank == "vcb":
        return fetch_vcb(d, use_cache=opts.get("cache", True))
    if bank == "exim":
        return fetch_exim(
            d,
            quote=opts.get("quote", "latest"),
            gold=opts.get("gold", True),
            brcd=opts.get("brcd", "1000"),
            use_cache=opts.get("cache", True),
        )
    raise ValueError(f"Ngân hàng không hỗ trợ: {bank}")


def parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()
