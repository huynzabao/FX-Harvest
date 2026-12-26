"""Bộ cào tỷ giá cho 9 ngân hàng thương mại Việt Nam.

Mọi ngân hàng được chuẩn hoá về cùng một schema dòng:
    bank, date (YYYY-MM-DD), code, name, variant,
    cash_buy, transfer_buy, transfer_sell, cash_sell,
    quote_no, quote_time
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import threading
from datetime import date, datetime
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT = 20
def _cache_dir() -> Path:
    if getattr(sys, "frozen", False):
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "FX-Harvest" / "cache"
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Caches" / "FX-Harvest"
        else:
            base = Path.home() / ".fx-harvest" / "cache"
    else:
        base = Path(__file__).parent / ".cache"
    base.mkdir(parents=True, exist_ok=True)
    return base


CACHE_DIR = _cache_dir()

_local = threading.local()

CURRENCY_NAMES_VI = {
    "USD": "Đô-la Mỹ",
    "EUR": "Đồng Euro",
    "GBP": "Bảng Anh",
    "JPY": "Yên Nhật",
    "AUD": "Đô-la Úc",
    "SGD": "Đô-la Singapore",
    "CHF": "Franc Thụy Sĩ",
    "HKD": "Đô-la Hồng Kông",
    "CAD": "Đô-la Canada",
    "THB": "Baht Thái Lan",
    "KRW": "Won Hàn Quốc",
    "CNY": "Nhân dân tệ",
    "NZD": "Đô-la New Zealand",
    "TWD": "Đô-la Đài Loan",
    "DKK": "Krone Đan Mạch",
    "INR": "Rupee Ấn Độ",
    "KWD": "Dinar Kuwait",
    "MYR": "Ringgit Malaysia",
    "NOK": "Krone Na Uy",
    "RUB": "Ruble Nga",
    "SAR": "Riyal Ả Rập Xê-út",
    "SEK": "Krona Thụy Điển",
    "AED": "Dirham UAE",
    "LAK": "Kip Lào",
    "KHR": "Riel Campuchia",
    "PHP": "Peso Philippines",
    "IDR": "Rupiah Indonesia",
    "CZK": "Koruna Séc",
    "HUF": "Forint Hungary",
    "PLN": "Zloty Ba Lan",
    "ZAR": "Rand Nam Phi",
}


class BankBlockedError(RuntimeError):
    """Lỗi khi máy chủ ngân hàng từ chối truy cập tự động (HTTP 403)."""


def _session() -> requests.Session:
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        s.headers.update(
            {
                "User-Agent": UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
            }
        )
        _local.session = s
    return s


def _request(method: str, url: str, **kwargs) -> requests.Response | None:
    """Gửi HTTP request với SSL fallback và xử lý nhẹ nhàng mã 404/403."""
    s = _session()
    kwargs.setdefault("timeout", TIMEOUT)
    try:
        r = s.request(method, url, **kwargs)
    except requests.exceptions.SSLError:
        r = s.request(method, url, verify=False, **kwargs)
    if r.status_code == 404:
        return None
    if r.status_code == 403:
        raise BankBlockedError(f"Máy chủ từ chối truy cập (HTTP 403): {url}")
    r.raise_for_status()
    return r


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


def _vi_name(code: str, raw: str = "") -> str:
    cleaned = _clean(raw)
    if cleaned and cleaned.upper() != code.upper():
        return cleaned
    return CURRENCY_NAMES_VI.get(code.upper(), code.upper())


def _canon_variant_label(base_code: str, raw_variant: str) -> str:
    bc = (base_code or "").strip().upper()
    v = _clean(raw_variant)
    if not v or v.upper() == bc:
        return ""
    if "50" in v and "100" in v:
        return f"{bc} (50-100)"
    has_1 = bool(re.search(r"(?<!\d)1(?!\d)", v))
    has_2 = bool(re.search(r"(?<!\d)2(?!\d)", v))
    has_5 = bool(re.search(r"(?<!\d)5(?!\d)", v))
    has_10 = bool(re.search(r"(?<!\d)10(?!\d)", v))
    has_20 = bool(re.search(r"(?<!\d)20(?!\d)", v))
    if has_1 and has_20:
        return f"{bc} (1-20)"
    if (has_5 or has_10) and has_20:
        return f"{bc} (5-20)"
    if has_1 and has_2:
        return f"{bc} (1-2)"
    if v.upper().startswith(bc):
        rest = v[len(bc):].strip(" -_()")
        return f"{bc} ({rest})" if rest else ""
    return f"{bc} ({v})"


def _name_with_variant(base_code: str, raw_name: str, raw_variant: str) -> str:
    base_name = _vi_name(base_code, raw_name)
    canon = _canon_variant_label(base_code, raw_variant)
    if not canon:
        return base_name
    if canon in base_name or ("(" in base_name and any(tok in base_name for tok in ("50", "20", "1-2", "1,2", "Dưới 5", "Mệnh giá"))):
        return base_name
    return f"{base_name} ({canon})"


def _sort_primary_rows(rows: list[dict]) -> list[dict]:
    """Đảm bảo dòng chính (có tỷ giá chuyển khoản, mệnh giá 50-100) đứng đầu mỗi mã cơ sở."""
    def key(r):
        has_tr = (r.get("transfer_buy") is not None) or (r.get("transfer_sell") is not None)
        v = r.get("variant") or ""
        has_var = bool(v)
        is_50_100 = "50" in v
        base = (r.get("base_code") or r.get("code") or "").split("(")[0].strip().upper()
        return (
            base,
            0 if has_tr else 1,
            0 if (not has_var or is_50_100) else 1,
            r.get("seq", 0),
        )

    rows.sort(key=key)
    for r in rows:
        r.pop("seq", None)
    return rows


def _assign_distinct_codes(rows: list[dict]) -> list[dict]:
    """Giữ toàn bộ các tùy chọn mệnh giá bằng mã riêng biệt, giữ mã gốc cho dòng chính."""
    if not rows:
        return rows
    normalized = []
    for r in rows:
        rr = dict(r)
        raw_code = (rr.get("code") or "").strip().upper()
        base = (rr.get("base_code") or raw_code.split("(", 1)[0]).strip().upper()
        if not base:
            continue
        rr["base_code"] = base
        normalized.append(rr)

    _sort_primary_rows(normalized)

    groups: dict[str, list[dict]] = {}
    for r in normalized:
        groups.setdefault(r["base_code"], []).append(r)

    out: list[dict] = []
    used_codes: set[str] = set()
    for base_code, group in groups.items():
        if len(group) == 1:
            r = group[0]
            r["code"] = base_code
            r["base_code"] = base_code
            r["variant"] = _canon_variant_label(base_code, r.get("variant") or "")
            r["is_sub_variant"] = False
            used_codes.add(base_code)
            out.append(r)
        else:
            for i, r in enumerate(group):
                if i == 0:
                    r["code"] = base_code
                    r["base_code"] = base_code
                    r["variant"] = _canon_variant_label(base_code, r.get("variant") or "") or f"{base_code} (50-100)"
                    r["is_sub_variant"] = False
                    used_codes.add(base_code)
                else:
                    vi = _canon_variant_label(base_code, r.get("variant") or "") or f"{base_code} (#{i + 1})"
                    cand = vi
                    if cand in used_codes:
                        cand = f"{vi} #{i + 1}"
                    r["code"] = cand
                    r["base_code"] = base_code
                    r["variant"] = vi
                    r["is_sub_variant"] = True
                    used_codes.add(cand)
                out.append(r)
    return out


# ----------------------------------------------------------------- cache ----
_MEM_CACHE: dict[str, dict] = {}
_MEM_LOCK = threading.Lock()


def _cache_get(key: str):
    with _MEM_LOCK:
        mem = _MEM_CACHE.get(key)
        if mem is not None:
            return copy.deepcopy(mem)
    p = CACHE_DIR / f"{key}.json"
    if p.exists():
        try:
            data = json.loads(p.read_text("utf-8"))
            with _MEM_LOCK:
                _MEM_CACHE[key] = copy.deepcopy(data)
            return data
        except Exception:
            return None
    return None


def _cache_put(key: str, value) -> None:
    with _MEM_LOCK:
        _MEM_CACHE[key] = copy.deepcopy(value)
    p = CACHE_DIR / f"{key}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), "utf-8")
    os.replace(tmp, p)


def _cacheable(d: date) -> bool:
    return d < date.today()


def clear_cache() -> int:
    with _MEM_LOCK:
        _MEM_CACHE.clear()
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

    r = _request(
        "GET",
        VCB_URL,
        params={"date": d.isoformat()},
        headers={"Referer": "https://www.vietcombank.com.vn/"},
    )
    rows = []
    if r is not None:
        payload = r.json()
        updated = payload.get("UpdatedDate") or ""
        if updated.startswith("0001"):
            updated = ""
        for idx, it in enumerate(payload.get("Data") or []):
            code = (it.get("currencyCode") or "").strip().upper()
            if not code:
                continue
            rows.append(
                {
                    "bank": "VCB",
                    "date": d.isoformat(),
                    "code": code,
                    "name": _vi_name(code, (it.get("currencyName") or "").title()),
                    "variant": "",
                    "seq": idx,
                    "cash_buy": _num(it.get("cash")),
                    "transfer_buy": _num(it.get("transfer")),
                    "transfer_sell": _num(it.get("sell")),
                    "cash_sell": _num(it.get("sell")),
                    "quote_no": None,
                    "quote_time": updated,
                }
            )
    result = {"fx": _sort_primary_rows(rows), "gold": [], "quote": None, "cached": False}
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


# --------------------------------------------------------------- eximbank ----
EXIM_BASE = "https://eximbank.com.vn/api/front/v1"


def _exim_get(endpoint: str, params: dict):
    r = _request(
        "GET",
        f"{EXIM_BASE}/{endpoint}",
        params=params,
        headers={"Referer": "https://eximbank.com.vn/"},
    )
    if r is None:
        return []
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
        code = (it.get("CCYCD") or "").strip().upper()
        raw_var = _clean(it.get("Cur_Type")) if kind == "fx" else ""
        variant = "" if raw_var.upper() == code else raw_var
        name_vn = _vi_name(code, it.get("Cur_NameVN") or "")
        rows.append(
            {
                "bank": "EXIM",
                "date": d.isoformat(),
                "code": code,
                "name": name_vn,
                "variant": variant,
                "seq": int(it.get("CCYCDSEQ") or 0),
                "cash_buy": _num(it.get("CSHBUYRT")),
                "transfer_buy": _num(it.get("TTBUYRT")),
                "transfer_sell": _num(it.get("TTSELLRT")),
                "cash_sell": _num(it.get("CSHSELLRT")),
                "quote_no": int(it["QUOTECNT"]) if str(it.get("QUOTECNT", "")).isdigit() else None,
                "quote_time": it.get("QUOTETM") or "",
            }
        )
    if kind == "fx":
        return _assign_distinct_codes(rows)
    rows.sort(key=lambda r: r.pop("seq", 0))
    return rows


def fetch_exim(
    d: date,
    quote: str = "latest",
    gold: bool = False,
    brcd: str = "1000",
    use_cache: bool = True,
) -> dict:
    key = f"exim_{d.isoformat()}_{quote}_{int(gold)}_{brcd}"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["fx"] = _assign_distinct_codes([dict(r) for r in hit.get("fx", [])])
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


# ------------------------------------------------------------------- bidv ----
BIDV_URL = "https://bidv.com.vn/ServicesBIDV/ExchangeDetailServlet"


def fetch_bidv(d: date, use_cache: bool = True) -> dict:
    key = f"bidv_{d.isoformat()}"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["fx"] = _assign_distinct_codes([dict(r) for r in hit.get("fx", [])])
            hit["cached"] = True
            return hit

    day_str = d.strftime("%d/%m/%Y")
    r = _request(
        "POST",
        BIDV_URL,
        data={"date": day_str, "lan_cong_bo": ""},
        headers={
            "Referer": "https://bidv.com.vn/vn/ty-gia-ngoai-te",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    rows = []
    hour = ""
    if r is not None:
        payload = r.json()
        # BIDV trả về ngày gần nhất (thứ 6) khi hỏi ngày nghỉ -> kiểm tra khớp ngày
        if payload.get("day_vi") == day_str and isinstance(payload.get("data"), list):
            hour = (payload.get("hour") or "").strip()
            q_time = f"{d.isoformat()}T{hour}" if hour else d.isoformat()
            for idx, it in enumerate(payload["data"]):
                raw_cur = (it.get("currency") or "").strip()
                if not raw_cur:
                    continue
                if "(" in raw_cur:
                    code = raw_cur.split("(", 1)[0].strip().upper()
                    variant = raw_cur
                else:
                    code = raw_cur.upper()
                    variant = ""
                sell = _num(it.get("ban"))
                rows.append(
                    {
                        "bank": "BIDV",
                        "date": d.isoformat(),
                        "code": code,
                        "name": _name_with_variant(code, it.get("nameVI") or "", variant),
                        "variant": variant,
                        "seq": idx,
                        "cash_buy": _num(it.get("muaTm")),
                        "transfer_buy": _num(it.get("muaCk")),
                        "transfer_sell": sell,
                        "cash_sell": sell,
                        "quote_no": hour or None,
                        "quote_time": q_time,
                    }
                )
    result = {
        "fx": _assign_distinct_codes(rows),
        "gold": [],
        "quote": {"fx": hour} if hour else None,
        "cached": False,
    }
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


# -------------------------------------------------------------- sacombank ----
STB_BASE = "https://www.sacombank.com.vn/cong-cu/ty-gia/_jcr_content.sacom.exchange-rate"


def fetch_sacombank(d: date, quote: str = "latest", use_cache: bool = True) -> dict:
    key = f"sacombank_{d.isoformat()}_{quote}"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["cached"] = True
            return hit

    hdrs = {"Referer": "https://www.sacombank.com.vn/cong-cu/ty-gia.html"}
    day_iso = d.isoformat()
    r = _request("GET", f"{STB_BASE}.versions.{day_iso}.json", headers=hdrs)
    rows = []
    ver = None
    total_ver = 0
    if r is not None:
        v_payload = r.json()
        versions = sorted(v_payload.get("data") or []) if v_payload.get("statusCode") == 200 else []
        if versions:
            total_ver = len(versions)
            ver = versions[-1] if quote == "latest" else versions[0]
            rr = _request("GET", f"{STB_BASE}.{day_iso}.{ver}.json", headers=hdrs)
            if rr is not None:
                d_payload = rr.json()
                for idx, it in enumerate(d_payload.get("data") or []):
                    code = (it.get("currencyCode") or "").strip().upper()
                    if not code:
                        continue
                    rows.append(
                        {
                            "bank": "STB",
                            "date": day_iso,
                            "code": code,
                            "name": _vi_name(code),
                            "variant": "",
                            "seq": idx,
                            "cash_buy": _num(it.get("bidInCash")),
                            "transfer_buy": _num(it.get("bidInTransfer")),
                            "transfer_sell": _num(it.get("offerInTransfer")),
                            "cash_sell": _num(it.get("offerInCash")),
                            "quote_no": total_ver,
                            "quote_time": f"{day_iso}T{ver}",
                        }
                    )
    result = {
        "fx": _sort_primary_rows(rows),
        "gold": [],
        "quote": {"fx": total_ver, "ver": ver} if ver else None,
        "cached": False,
    }
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


# ------------------------------------------------------------ techcombank ----
TCB_URL = "https://techcombank.com/content/techcombank/web/vn/vi/cong-cu-tien-ich/ty-gia/_jcr_content.exchange-rates.{day}.integration.json"


def fetch_techcombank(d: date, use_cache: bool = True) -> dict:
    key = f"tcb_{d.isoformat()}"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["fx"] = _assign_distinct_codes([dict(r) for r in hit.get("fx", [])])
            hit["cached"] = True
            return hit

    r = _request(
        "GET",
        TCB_URL.format(day=d.isoformat()),
        headers={"Referer": "https://techcombank.com/cong-cu-tien-ich/ty-gia"},
    )
    rows = []
    total_updates = 0
    if r is not None:
        payload = r.json()
        ex = payload.get("exchangeRate") or {}
        items = ex.get("data") or []
        times = ex.get("updatedTimes") or []
        total_updates = len(times)
        q_time = f"{d.isoformat()}T{times[0]}" if times else ""
        for idx, it in enumerate(items):
            code = (it.get("sourceCurrency") or "").strip().upper()
            if not code:
                continue
            label = (it.get("label") or "").strip()
            variant = label if label and label.upper() != code else ""
            ask_tr = _num(it.get("askRate"))
            ask_cash = _num(it.get("askRateTM")) or ask_tr
            rows.append(
                {
                    "bank": "TCB",
                    "date": d.isoformat(),
                    "code": code,
                    "name": _name_with_variant(code, "", variant),
                    "variant": variant,
                    "seq": idx,
                    "cash_buy": _num(it.get("bidRateTM")),
                    "transfer_buy": _num(it.get("bidRateCK")),
                    "transfer_sell": ask_tr,
                    "cash_sell": ask_cash,
                    "quote_no": total_updates or None,
                    "quote_time": q_time or (it.get("inputDate") or ""),
                }
            )
    result = {
        "fx": _assign_distinct_codes(rows),
        "gold": [],
        "quote": {"fx": total_updates} if total_updates else None,
        "cached": False,
    }
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


# -------------------------------------------------------------------- acb ----
ACB_URL = "https://acb.com.vn/api/front/v1/currency"


def fetch_acb(d: date, use_cache: bool = True) -> dict:
    key = f"acb_{d.isoformat()}_v2"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["cached"] = True
            return hit

    r = _request(
        "GET",
        ACB_URL,
        params={"currency": "VND", "effectiveDateTime": f"{d.isoformat()}T23:59:59.999"},
        headers={"Referer": "https://acb.com.vn/"},
    )
    rows = []
    max_seq = 0
    usd_denom_labels = {
        3: ("USD (50-100)", "Đô-la Mỹ (USD 50-100)"),
        2: ("USD (5-20)", "Đô-la Mỹ (USD 5-20)"),
        1: ("USD (1-2)", "Đô-la Mỹ (USD 1-2)"),
    }
    if r is not None:
        items = r.json()
        if isinstance(items, list) and items:
            max_seq = max((int(x.get("maxSequence") or 0) for x in items if isinstance(x, dict)), default=0)
            # ACB trả về maxSequence == 0 vào ngày nghỉ / chưa niêm yết mới
            if max_seq > 0:
                grouped: dict[str, dict] = {}
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    code = (it.get("exchangeCurrency") or "").strip().upper()
                    if not code:
                        continue
                    g = grouped.setdefault(
                        code,
                        {
                            "transfer_buy": None,
                            "transfer_sell": None,
                            "max_cash_sell": None,
                            "max_cash_sell_denom": -1,
                            "max_cash_buy": None,
                            "max_cash_buy_denom": -1,
                            "denoms": {},
                            "seq_no": 0,
                        },
                    )
                    rate = _num(it.get("exchangeRate"))
                    deal = (it.get("dealType") or "").upper()
                    inst = (it.get("instrumentType") or "").upper()
                    raw_denom = it.get("denomination")
                    denom = int(raw_denom) if raw_denom is not None and str(raw_denom).strip().lstrip("-").isdigit() else None
                    g["seq_no"] = max(g["seq_no"], int(it.get("maxSequence") or 0))
                    if deal == "BID" and inst == "TRANSFER":
                        g["transfer_buy"] = rate
                    elif deal == "ASK" and inst == "TRANSFER":
                        g["transfer_sell"] = rate
                    elif inst == "CASH":
                        dn_key = denom if denom is not None else -1
                        dn_entry = g["denoms"].setdefault(dn_key, {"cash_buy": None, "cash_sell": None})
                        if deal == "BID":
                            dn_entry["cash_buy"] = rate
                            if dn_key >= g["max_cash_buy_denom"]:
                                g["max_cash_buy"] = rate
                                g["max_cash_buy_denom"] = dn_key
                        elif deal == "ASK":
                            dn_entry["cash_sell"] = rate
                            if dn_key >= g["max_cash_sell_denom"]:
                                g["max_cash_sell"] = rate
                                g["max_cash_sell_denom"] = dn_key

                seq_idx = 0
                for code, g in grouped.items():
                    valid_denoms = sorted((k for k in g["denoms"] if k >= 0), reverse=True)
                    if len(valid_denoms) > 1:
                        for dn in valid_denoms:
                            dn_entry = g["denoms"][dn]
                            if code == "USD" and dn in usd_denom_labels:
                                raw_var, name_vi = usd_denom_labels[dn]
                            else:
                                raw_var = f"{code} (Mệnh giá {dn})"
                                name_vi = f"{_vi_name(code)} (Mệnh giá {dn})"
                            rows.append(
                                {
                                    "bank": "ACB",
                                    "date": d.isoformat(),
                                    "code": code,
                                    "name": name_vi,
                                    "variant": raw_var,
                                    "seq": seq_idx,
                                    "cash_buy": dn_entry["cash_buy"],
                                    "transfer_buy": g["transfer_buy"],
                                    "transfer_sell": g["transfer_sell"],
                                    "cash_sell": dn_entry["cash_sell"] if dn_entry["cash_sell"] is not None else g["max_cash_sell"],
                                    "quote_no": g["seq_no"] or max_seq,
                                    "quote_time": d.isoformat(),
                                }
                            )
                            seq_idx += 1
                    else:
                        rows.append(
                            {
                                "bank": "ACB",
                                "date": d.isoformat(),
                                "code": code,
                                "name": _vi_name(code),
                                "variant": "",
                                "seq": seq_idx,
                                "cash_buy": g["max_cash_buy"],
                                "transfer_buy": g["transfer_buy"],
                                "transfer_sell": g["transfer_sell"],
                                "cash_sell": g["max_cash_sell"],
                                "quote_no": g["seq_no"] or max_seq,
                                "quote_time": d.isoformat(),
                            }
                        )
                        seq_idx += 1
    result = {
        "fx": _assign_distinct_codes(rows),
        "gold": [],
        "quote": {"fx": max_seq} if max_seq else None,
        "cached": False,
    }
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


# ----------------------------------------------------------------- vpbank ----
VPB_URL = "https://www.vpbank.com.vn/uiux-api/api/exchange-rate"


def fetch_vpbank(d: date, quote: str = "latest", use_cache: bool = True) -> dict:
    key = f"vpbank_{d.isoformat()}_{quote}_v2"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["cached"] = True
            return hit

    r = _request(
        "GET",
        VPB_URL,
        params={"date": d.isoformat()},
        headers={"Referer": "https://www.vpbank.com.vn/"},
    )
    rows = []
    total_snaps = 0
    if r is not None:
        snaps = r.json()
        if isinstance(snaps, list) and snaps:
            total_snaps = len(snaps)
            snap = snaps[-1] if quote == "latest" else snaps[0]
            q_time = snap.get("effectiveTime") or d.isoformat()
            seq_idx = 0
            for it in snap.get("exchangeRates") or []:
                code = (it.get("currency") or "").strip().upper()
                if not code:
                    continue
                denoms = it.get("denominations") or []
                if code != "XAU" and denoms:
                    for dn in denoms:
                        raw_var = _clean(dn.get("currency") or dn.get("currencyPair") or "")
                        dn_name = _vi_name(code, dn.get("currencyName") or it.get("currencyName") or "")
                        dn_cb = _num(dn.get("buyCash"))
                        dn_cs = _num(dn.get("sellCash"))
                        dn_tb = _num(dn.get("buyTransfer"))
                        dn_ts = _num(dn.get("sellTransfer"))
                        rows.append(
                            {
                                "bank": "VPB",
                                "date": d.isoformat(),
                                "code": code,
                                "name": dn_name,
                                "variant": raw_var,
                                "seq": seq_idx,
                                "cash_buy": dn_cb if dn_cb is not None else _num(it.get("buyCash")),
                                "transfer_buy": dn_tb if dn_tb is not None else _num(it.get("buyTransfer")),
                                "transfer_sell": dn_ts if dn_ts is not None else _num(it.get("sellTransfer")),
                                "cash_sell": dn_cs if dn_cs is not None else _num(it.get("sellCash")),
                                "quote_no": total_snaps,
                                "quote_time": q_time,
                            }
                        )
                        seq_idx += 1
                else:
                    cash_buy = _num(it.get("buyCash"))
                    cash_sell = _num(it.get("sellCash"))
                    rows.append(
                        {
                            "bank": "VPB",
                            "date": d.isoformat(),
                            "code": code,
                            "name": _vi_name(code, it.get("currencyName") or ""),
                            "variant": "",
                            "seq": seq_idx,
                            "cash_buy": cash_buy,
                            "transfer_buy": _num(it.get("buyTransfer")),
                            "transfer_sell": _num(it.get("sellTransfer")),
                            "cash_sell": cash_sell,
                            "quote_no": total_snaps,
                            "quote_time": q_time,
                        }
                    )
                    seq_idx += 1
    result = {
        "fx": _assign_distinct_codes(rows),
        "gold": [],
        "quote": {"fx": total_snaps} if total_snaps else None,
        "cached": False,
    }
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


# ----------------------------------------------------------------- tpbank ----
TPB_PAGE_URL = "https://tpb.vn/cong-cu-tinh-toan/ty-gia-ngoai-te"
TPB_API_URL = "https://tpb.vn/CMCWPCoreAPI/api/public-service/get-currency-rate-core"


def _tpb_token(refresh: bool = False) -> str:
    s = _session()
    tok = getattr(_local, "tpb_token", "")
    if tok and not refresh:
        return tok
    r = _request(
        "GET",
        TPB_PAGE_URL,
        headers={"Accept": "text/html,application/xhtml+xml,*/*", "Referer": "https://tpb.vn/"},
    )
    if r is None:
        return ""
    m = re.search(
        r'id=["\']sessionToken["\'][^>]*value=["\']([^"\']+)["\']'
        r'|value=["\']([^"\']+)["\'][^>]*id=["\']sessionToken["\']',
        r.text,
    )
    tok = (m.group(1) or m.group(2)) if m else ""
    _local.tpb_token = tok
    return tok


def fetch_tpbank(d: date, use_cache: bool = True) -> dict:
    key = f"tpbank_{d.isoformat()}"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["cached"] = True
            return hit

    tok = _tpb_token()
    hdrs = {"Origin": "https://tpb.vn", "Referer": TPB_PAGE_URL}
    payload_req = {"type": "0", "RATE_DATE": d.strftime("%Y%m%d"), "token": tok}
    r = _request("POST", TPB_API_URL, json=payload_req, headers=hdrs)
    res_json = r.json() if r is not None else {}
    if res_json.get("STATUS_CODE") != "00":
        tok = _tpb_token(refresh=True)
        if tok:
            payload_req["token"] = tok
            r = _request("POST", TPB_API_URL, json=payload_req, headers=hdrs)
            res_json = r.json() if r is not None else {}

    rows = []
    if res_json.get("STATUS_CODE") == "00":
        items = res_json.get("DATA") or []
        day_vn = d.strftime("%d/%m/%Y")
        # TPBank trả dữ liệu ngày giao dịch gần nhất nếu là cuối tuần/ngày lễ
        if items and day_vn in (items[0].get("RATE_DATE") or ""):
            for idx, it in enumerate(items):
                code = (it.get("CCY") or "").strip().upper()
                if not code:
                    continue
                rate_dt = (it.get("RATE_DATE") or "").strip()
                time_part = rate_dt.split(" ", 1)[0] if " " in rate_dt else ""
                q_time = f"{d.isoformat()}T{time_part}" if time_part else d.isoformat()
                rows.append(
                    {
                        "bank": "TPB",
                        "date": d.isoformat(),
                        "code": code,
                        "name": _vi_name(code),
                        "variant": "",
                        "seq": idx,
                        "cash_buy": _num(it.get("CASH_BUY_RATE")),
                        "transfer_buy": _num(it.get("TRANSFER_BUY_RATE")),
                        "transfer_sell": _num(it.get("TRANSFER_SALE_RATE")),
                        "cash_sell": _num(it.get("CASH_SALE_RATE")),
                        "quote_no": time_part or None,
                        "quote_time": q_time,
                    }
                )
    result = {"fx": _sort_primary_rows(rows), "gold": [], "quote": None, "cached": False}
    if use_cache and _cacheable(d):
        _cache_put(key, result)
    return result


# ---------------------------------------------------------------- mb bank ----
MB_URL = "https://www.mbbank.com.vn/mb-website/v1/exchange-rate-terms"


def fetch_mbbank(d: date, use_cache: bool = True) -> dict:
    key = f"mbbank_{d.isoformat()}"
    if use_cache and _cacheable(d):
        hit = _cache_get(key)
        if hit is not None:
            hit["cached"] = True
            return hit

    try:
        r = _request(
            "GET",
            MB_URL,
            params={"languageCode": "vi", "date": d.isoformat()},
            headers={"Referer": "https://www.mbbank.com.vn/"},
        )
    except BankBlockedError as err:
        raise BankBlockedError(
            "MB Bank từ chối truy cập tự động (HTTP 403 - tường lửa Akamai)"
        ) from err

    rows = []
    if r is not None:
        payload = r.json()
        items = payload.get("data") or payload.get("exchangeRates") or (
            payload if isinstance(payload, list) else []
        )
        for idx, it in enumerate(items if isinstance(items, list) else []):
            if not isinstance(it, dict):
                continue
            code = (
                it.get("currencyCode") or it.get("currency") or it.get("ccy") or ""
            ).strip().upper()
            if not code:
                continue
            rows.append(
                {
                    "bank": "MB",
                    "date": d.isoformat(),
                    "code": code,
                    "name": _vi_name(code, it.get("currencyName") or ""),
                    "variant": "",
                    "seq": idx,
                    "cash_buy": _num(it.get("cashBuy") or it.get("buyCash")),
                    "transfer_buy": _num(it.get("transferBuy") or it.get("buyTransfer")),
                    "transfer_sell": _num(it.get("transferSell") or it.get("sellTransfer") or it.get("sell")),
                    "cash_sell": _num(it.get("cashSell") or it.get("sellCash") or it.get("sell")),
                    "quote_no": it.get("term") or None,
                    "quote_time": it.get("effectiveDate") or d.isoformat(),
                }
            )
    result = {"fx": _sort_primary_rows(rows), "gold": [], "quote": None, "cached": False}
    if use_cache and _cacheable(d) and rows:
        _cache_put(key, result)
    return result


# --------------------------------------------------------------- registry ----
BANKS = {
    "vcb": {"name": "Vietcombank", "short": "VCB", "available": True, "note": ""},
    "exim": {"name": "Eximbank", "short": "EXIM", "available": True, "note": ""},
    "bidv": {"name": "BIDV", "short": "BIDV", "available": True, "note": ""},
    "acb": {"name": "ACB", "short": "ACB", "available": True, "note": ""},
    "vpbank": {"name": "VPBank", "short": "VPB", "available": True, "note": ""},
    "techcombank": {"name": "Techcombank", "short": "TCB", "available": True, "note": ""},
    "sacombank": {"name": "Sacombank", "short": "STB", "available": True, "note": ""},
    "mbbank": {
        "name": "MB Bank",
        "short": "MB",
        "available": False,
        "note": "Máy chủ MB Bank đang chặn truy cập tự động (HTTP 403)",
    },
    "tpbank": {"name": "TPBank", "short": "TPB", "available": True, "note": ""},
}


def fetch(bank: str, d: date, opts: dict | None = None) -> dict:
    opts = opts or {}
    use_cache = opts.get("cache", True)
    quote = opts.get("quote", "latest")
    if bank == "vcb":
        return fetch_vcb(d, use_cache=use_cache)
    if bank == "exim":
        return fetch_exim(
            d,
            quote=quote,
            gold=opts.get("gold", False),
            brcd=opts.get("brcd", "1000"),
            use_cache=use_cache,
        )
    if bank == "bidv":
        return fetch_bidv(d, use_cache=use_cache)
    if bank == "sacombank":
        return fetch_sacombank(d, quote=quote, use_cache=use_cache)
    if bank == "techcombank":
        return fetch_techcombank(d, use_cache=use_cache)
    if bank == "acb":
        return fetch_acb(d, use_cache=use_cache)
    if bank == "vpbank":
        return fetch_vpbank(d, quote=quote, use_cache=use_cache)
    if bank == "tpbank":
        return fetch_tpbank(d, use_cache=use_cache)
    if bank == "mbbank":
        return fetch_mbbank(d, use_cache=use_cache)
    raise ValueError(f"Ngân hàng không hỗ trợ: {bank}")


def parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()
