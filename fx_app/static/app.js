(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pad = (n) => String(n).padStart(2, "0");
  const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const parse = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
  const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const todayIso = () => iso(new Date());
  const fmtDate = (s) => (s && s.length === 10 && s[4] === "-") ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)}` : (() => { const d = parse(s); return `${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()}`; })();
  const fmtShort = (s) => (s && s.length === 10 && s[4] === "-") ? `${s.slice(8, 10)}/${s.slice(5, 7)}` : (() => { const d = parse(s); return `${pad(d.getDate())}/${pad(d.getMonth() + 1)}`; })();
  const baseCurOf = (code) => String(code || "").split("(", 1)[0].trim().toUpperCase();
  const nf2 = new Intl.NumberFormat("vi-VN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const nf = (v) => (v == null || isNaN(v) ? "—" : nf2.format(v));
  const DEFAULT_CURS = ["USD", "EUR", "AUD", "JPY", "GBP", "SGD", "CHF", "HKD", "CAD", "THB", "KRW"];

  const LS_KEY = "fxharvest_biz:v2";
  const saved = (() => { try { return JSON.parse(localStorage.getItem(LS_KEY)) || {}; } catch { return {}; } })();

  const S = {
    banks: [
      { id: "vcb", name: "Vietcombank", short: "VCB", available: true, note: "" },
      { id: "exim", name: "Eximbank", short: "EXIM", available: true, note: "" },
      { id: "bidv", name: "BIDV", short: "BIDV", available: true, note: "" },
      { id: "acb", name: "ACB", short: "ACB", available: true, note: "" },
      { id: "vpbank", name: "VPBank", short: "VPB", available: true, note: "" },
      { id: "techcombank", name: "Techcombank", short: "TCB", available: true, note: "" },
      { id: "sacombank", name: "Sacombank", short: "STB", available: true, note: "" },
      { id: "mbbank", name: "MB Bank", short: "MB", available: false, note: "Máy chủ MB Bank đang chặn truy cập tự động (HTTP 403)" },
      { id: "tpbank", name: "TPBank", short: "TPB", available: true, note: "" },
    ],
    selectedBanks: Array.isArray(saved.selectedBanks) && saved.selectedBanks.length ? saved.selectedBanks : ["vcb"],
    selectedCurrencies: Array.isArray(saved.selectedCurrencies) && saved.selectedCurrencies.length ? saved.selectedCurrencies : ["USD"],
    multiBanks: Array.isArray(saved.selectedBanks) && saved.selectedBanks.length > 1,
    multiCurrencies: Array.isArray(saved.selectedCurrencies) && saved.selectedCurrencies.length > 1,
    focusBankId: saved.focusBankId || (Array.isArray(saved.selectedBanks) && saved.selectedBanks[0]) || "vcb",
    focusCurrency: saved.focusCurrency || (Array.isArray(saved.selectedCurrencies) && saved.selectedCurrencies[0]) || "USD",
    tableMode: "history",
    rows: [],
    loading: false,
    es: null,
    fetchStartMs: 0,
    lastError: "",
    appVersion: "1.4.0",
    fbKind: "bug",
    fbImage: null,
    fbSending: false,
    fbHasWebhook: false,
  };

  function fmtDuration(sec) {
    const s = Math.max(1, Math.round(sec));
    if (s < 60) return `${s} giây`;
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return rem ? `${m} phút ${rem} giây` : `${m} phút`;
  }

  function computeEtaInfo() {
    const validBanks = S.selectedBanks.filter((id) => getBank(id).available !== false);
    const sVal = $("#startDate")?.value || "";
    const eVal = $("#endDate")?.value || sVal;
    if (!validBanks.length) {
      return { ok: false, muted: true, text: "Chọn ngân hàng để xem thời gian dự kiến" };
    }
    if (!sVal) {
      return { ok: false, muted: true, text: "Chọn khoảng ngày để xem thời gian dự kiến" };
    }
    let s = sVal;
    let e = eVal < s ? s : eVal;
    const tStr = todayIso();
    if (e > tStr) e = tStr;
    if (s > e) s = e;
    const days = Math.max(1, Math.round((parse(e) - parse(s)) / 86400000) + 1);
    if (days > 800) {
      return {
        ok: false,
        warn: true,
        days,
        banks: validBanks.length,
        text: `Khoảng ngày (${days} ngày) vượt giới hạn 800 ngày/lần`,
      };
    }
    const tasks = validBanks.length * days;
    // 8 luồng song song, ~0.08s/lượt + ~0.6s khởi tạo kết nối
    const estSec = Math.max(2, Math.ceil(0.6 + tasks * 0.08));
    return {
      ok: true,
      days,
      banks: validBanks.length,
      tasks,
      estSec,
      text: `Dự kiến tải: ~${fmtDuration(estSec)} (${validBanks.length} NH · ${days} ngày)`,
    };
  }

  function renderEta() {
    const badge = $("#etaBadge");
    const txt = $("#etaText");
    if (!badge || !txt) return;
    const info = computeEtaInfo();
    badge.classList.toggle("is-warn", !!info.warn);
    badge.classList.toggle("is-muted", !!info.muted);
    txt.textContent = info.text;
  }

  function dismissBootSplash() {
    const sp = $("#bootSplash");
    if (!sp || sp.classList.contains("is-done")) return;
    sp.classList.add("is-done");
    setTimeout(() => sp.remove(), 280);
  }

  function toast(msg, kind = "", opts = {}) {
    if (kind === "err" && msg) S.lastError = String(msg);
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    const span = document.createElement("span");
    span.textContent = msg;
    el.appendChild(span);
    if (kind === "err" && opts.reportable !== false) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "toast-act";
      btn.textContent = "Báo lỗi";
      btn.addEventListener("click", () => {
        el.remove();
        openFeedbackModal("bug");
      });
      el.appendChild(btn);
    }
    $("#toasts").appendChild(el);
    const ttl = kind === "err" ? 5200 : 3400;
    setTimeout(() => { el.style.opacity = "0"; el.style.transition = ".25s"; }, ttl);
    setTimeout(() => el.remove(), ttl + 300);
  }

  function savePrefs() {
    localStorage.setItem(LS_KEY, JSON.stringify({
      selectedBanks: S.selectedBanks,
      selectedCurrencies: S.selectedCurrencies,
      multiBanks: S.multiBanks,
      multiCurrencies: S.multiCurrencies,
      focusBankId: S.focusBankId,
      focusCurrency: S.focusCurrency,
      start: $("#startDate").value,
      end: $("#endDate").value,
    }));
  }

  function getBank(id) {
    return S.banks.find((b) => b.id === id) || S.banks[0];
  }

  function ensureFocusValid() {
    if (S.selectedBanks.length && !S.selectedBanks.includes(S.focusBankId)) {
      S.focusBankId = S.selectedBanks[0];
    }
    if (S.selectedCurrencies.length && !S.selectedCurrencies.includes(S.focusCurrency)) {
      S.focusCurrency = S.selectedCurrencies[0];
    }
  }

  function initDates() {
    const t = new Date();
    const tStr = iso(t);
    const sEl = $("#startDate");
    const eEl = $("#endDate");
    sEl.max = tStr;
    eEl.max = tStr;
    const defaultStart = iso(addDays(t, -14));
    sEl.value = saved.start && saved.start <= tStr ? saved.start : defaultStart;
    eEl.value = saved.end && saved.end <= tStr ? saved.end : tStr;
    if (eEl.value < sEl.value) eEl.value = sEl.value;
    highlightRangeBtn();
  }

  function quarterBounds(type) {
    const now = new Date();
    const y = now.getFullYear();
    const tStr = iso(now);
    const clamp = (d) => (d > tStr ? tStr : d);
    if (type === "year") return [clamp(`${y}-01-01`), clamp(`${y}-12-31`)];
    const q = Number(type.slice(1));
    const startMonth = (q - 1) * 3;
    const s = iso(new Date(y, startMonth, 1));
    const e = iso(new Date(y, startMonth + 3, 0));
    return [clamp(s), clamp(e)];
  }

  function highlightRangeBtn() {
    const s = $("#startDate").value;
    const e = $("#endDate").value;
    $$("#quickRanges .pill-btn").forEach((btn) => {
      const [qs, qe] = quarterBounds(btn.dataset.range);
      btn.classList.toggle("active", s === qs && e === qe);
    });
  }

  function renderBanks() {
    $("#bankCount").textContent = String(S.selectedBanks.length);
    const mBtn = $("#bankMultiBtn");
    mBtn.classList.toggle("active", S.multiBanks);
    mBtn.setAttribute("aria-pressed", String(S.multiBanks));
    const grid = $("#bankGrid");
    grid.classList.toggle("is-multi", S.multiBanks);
    grid.innerHTML = S.banks.map((b) => {
      const active = S.selectedBanks.includes(b.id);
      const unavail = b.available === false;
      const title = unavail && b.note ? ` title="${esc(b.note)}"` : "";
      return `<button type="button" class="pill bank-pill ${active ? "active" : ""} ${unavail ? "is-unavailable" : ""}" data-bank="${esc(b.id)}" aria-pressed="${active}"${title}>${esc(b.name)}</button>`;
    }).join("");
  }

  function sortCurrencyCodes(codes) {
    const groups = new Map();
    const baseOrder = [];
    codes.forEach((code) => {
      const base = baseCurOf(code);
      if (!groups.has(base)) {
        groups.set(base, []);
        baseOrder.push(base);
      }
      const list = groups.get(base);
      if (!list.includes(code)) list.push(code);
    });
    const orderedBases = DEFAULT_CURS.filter((b) => groups.has(b));
    baseOrder.forEach((b) => { if (!orderedBases.includes(b)) orderedBases.push(b); });
    const out = [];
    orderedBases.forEach((b) => {
      const list = groups.get(b);
      list.sort((a, c) => (a === b ? -1 : c === b ? 1 : a.localeCompare(c, "en")));
      list.forEach((code) => out.push(code));
    });
    return out;
  }

  function availableCurrencies() {
    if (!S.rows.length) {
      const base = [...DEFAULT_CURS];
      S.selectedCurrencies.forEach((c) => { if (!base.includes(c)) base.push(c); });
      return sortCurrencyCodes(base);
    }
    const seen = new Set();
    const present = [];
    S.rows.forEach((r) => {
      if (!seen.has(r.code)) { seen.add(r.code); present.push(r.code); }
    });
    S.selectedCurrencies.forEach((c) => {
      if (!seen.has(c)) { seen.add(c); present.push(c); }
    });
    return sortCurrencyCodes(present);
  }

  function currencyDisplayLabel(code) {
    const base = baseCurOf(code);
    if (code === base && S.rows.length) {
      const hasSub = S.rows.some((r) => baseCurOf(r.code) === base && r.is_sub_variant && S.selectedBanks.includes(r.bankId));
      if (hasSub) {
        const focusRow = S.rows.find((r) => r.code === code && r.bankId === S.focusBankId && r.variant)
          || S.rows.find((r) => r.code === code && S.selectedBanks.includes(r.bankId) && r.variant);
        if (focusRow && focusRow.variant) return focusRow.variant;
      }
    }
    return code;
  }

  function renderCurrencies() {
    const curs = availableCurrencies();
    $("#curCount").textContent = String(S.selectedCurrencies.length);
    const mBtn = $("#curMultiBtn");
    mBtn.classList.toggle("active", S.multiCurrencies);
    mBtn.setAttribute("aria-pressed", String(S.multiCurrencies));
    const pills = $("#curPills");
    pills.classList.toggle("is-multi", S.multiCurrencies);
    pills.innerHTML = curs.map((c) => {
      const active = S.selectedCurrencies.includes(c);
      const label = currencyDisplayLabel(c);
      return `<button type="button" class="pill cur-pill ${active ? "active" : ""}" data-cur="${esc(c)}" aria-pressed="${active}">${esc(label)}</button>`;
    }).join("");
  }

  function renderPairSelector() {
    ensureFocusValid();
    const sel = $("#pairSelect");
    const pairs = [];
    S.selectedBanks.forEach((bid) => {
      const b = getBank(bid);
      S.selectedCurrencies.forEach((ccy) => {
        pairs.push({ key: `${bid}|${ccy}`, label: `${b.name} · ${currencyDisplayLabel(ccy)}` });
      });
    });
    if (pairs.length <= 1) {
      sel.classList.add("hidden");
      return;
    }
    sel.classList.remove("hidden");
    sel.innerHTML = pairs.map((p) => `<option value="${esc(p.key)}">${esc(p.label)}</option>`).join("");
    sel.value = `${S.focusBankId}|${S.focusCurrency}`;
  }

  function isCashTierSeries(series) {
    if (!series.length) return false;
    return series.some((r) => r.is_sub_variant)
      || !series.some((r) => r.transfer_buy != null || r.transfer_sell != null);
  }

  function seriesRates(r, cashMode) {
    const buy = cashMode ? r.cash_buy : r.transfer_buy;
    const sell = cashMode ? (r.cash_sell ?? r.transfer_sell) : r.transfer_sell;
    const mid = (buy != null && sell != null) ? (buy + sell) / 2 : null;
    return { buy, sell, mid };
  }

  function midRate(r) {
    if (!r || r.transfer_buy == null || r.transfer_sell == null) return null;
    return (r.transfer_buy + r.transfer_sell) / 2;
  }

  function focusBankRows() {
    const bank = getBank(S.focusBankId);
    return S.rows.filter((r) => r.bankId === bank.id || r.bank === bank.short);
  }

  function currencySeries() {
    return focusBankRows()
      .filter((r) => r.code === S.focusCurrency)
      .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
  }

  function renderKpis() {
    ensureFocusValid();
    if (!S.selectedBanks.length || !S.selectedCurrencies.length) {
      $("#kpiStrip").innerHTML = "";
      return;
    }
    const series = currencySeries();
    if (!series.length) {
      $("#kpiStrip").innerHTML = "";
      return;
    }
    const latest = series[series.length - 1];
    const bank = getBank(S.focusBankId);
    const cashMode = isCashTierSeries(series);
    const { buy, sell, mid } = seriesRates(latest, cashMode);
    const displayCcy = currencyDisplayLabel(S.focusCurrency);
    const qt = latest.quote_time && latest.quote_time.length >= 16 ? latest.quote_time.slice(11, 16) : "";
    const qNo = latest.quote_no != null ? String(latest.quote_no) : "";
    const quoteRef = qNo && !qNo.includes(":")
      ? `Bảng #${qNo}${qt ? ` · ${qt}` : ""}`
      : qt
        ? `Cập nhật ${qt}`
        : qNo
          ? `Cập nhật ${qNo}`
          : "Niêm yết cuối ngày";

    const vals = series.flatMap((r) => {
      const x = seriesRates(r, cashMode);
      return [x.buy, x.sell];
    }).filter((v) => v != null);
    const minV = vals.length ? Math.min(...vals) : null;
    const maxV = vals.length ? Math.max(...vals) : null;

    const buyLabel = cashMode ? `Mua tiền mặt (${displayCcy})` : `Mua chuyển khoản (${displayCcy})`;
    const sellLabel = cashMode ? `Bán tiền mặt (${displayCcy})` : `Bán chuyển khoản (${displayCcy})`;
    const midLabel = cashMode ? "Tỷ giá TB tiền mặt" : "Tỷ giá trung bình";
    const midSub = cashMode ? "(Mua TM + Bán TM) / 2" : "(Mua CK + Bán CK) / 2";
    const buySub = (!cashMode && latest.cash_buy != null)
      ? `${esc(bank.name)} · ${fmtDate(latest.date)} · Mua TM ${nf(latest.cash_buy)}`
      : `${esc(bank.name)} · ${fmtDate(latest.date)}`;

    $("#kpiStrip").innerHTML = `
      <div class="kpi glass">
        <div class="kpi-title">${esc(buyLabel)}</div>
        <div class="kpi-val is-buy">${nf(buy)}</div>
        <div class="kpi-sub">${buySub}</div>
      </div>
      <div class="kpi glass">
        <div class="kpi-title">${esc(sellLabel)}</div>
        <div class="kpi-val is-sell">${nf(sell)}</div>
        <div class="kpi-sub">${esc(quoteRef)}</div>
      </div>
      <div class="kpi glass">
        <div class="kpi-title">${esc(midLabel)}</div>
        <div class="kpi-val">${nf(mid)}</div>
        <div class="kpi-sub">${esc(midSub)}</div>
      </div>
      <div class="kpi glass">
        <div class="kpi-title">Kỳ dữ liệu</div>
        <div class="kpi-val">${series.length} ngày</div>
        <div class="kpi-sub">Thấp nhất ${nf(minV)} – Cao nhất ${nf(maxV)}</div>
      </div>
    `;
  }

  function niceTicks(min, max, count) {
    const span = max - min || 1;
    const rawStep = span / count;
    const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
    const err = rawStep / mag;
    const step = (err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1) * mag;
    const out = [];
    for (let v = Math.floor(min / step) * step; v <= max + step * 0.4; v += step) {
      out.push(+v.toFixed(6));
    }
    return out;
  }

  function renderChart() {
    ensureFocusValid();
    const box = $("#chartBox");
    if (!S.selectedBanks.length || !S.selectedCurrencies.length) {
      $("#chartTitle").textContent = "Diễn biến tỷ giá";
      $("#chartSub").textContent = "";
      box.innerHTML = `<div class="chart-empty">Hãy chọn ngân hàng và ngoại tệ để xem tỷ giá.</div>`;
      return;
    }
    const series = currencySeries();
    const bank = getBank(S.focusBankId);
    const displayCcy = currencyDisplayLabel(S.focusCurrency);
    const cashMode = isCashTierSeries(series);
    if ($("#lgBuyLabel")) $("#lgBuyLabel").textContent = cashMode ? "Mua tiền mặt" : "Mua chuyển khoản";
    if ($("#lgSellLabel")) $("#lgSellLabel").textContent = cashMode ? "Bán tiền mặt" : "Bán chuyển khoản";
    if ($("#lgMidLabel")) $("#lgMidLabel").textContent = cashMode ? "Tỷ giá TB tiền mặt" : "Tỷ giá trung bình";

    $("#chartTitle").textContent = `Diễn biến tỷ giá ${displayCcy} — ${bank.name}`;
    $("#chartSub").textContent = series.length
      ? `${fmtDate(series[0].date)} – ${fmtDate(series[series.length - 1].date)} (${series.length} ngày giao dịch)`
      : `Chưa có dữ liệu cho ${bank.name} (${displayCcy})`;

    const pts = [];
    for (let i = 0; i < series.length; i++) {
      const r = series[i];
      const sr = seriesRates(r, cashMode);
      if (sr.buy != null || sr.sell != null) {
        pts.push({
          date: r.date,
          dmy: r._dmy || fmtDate(r.date),
          t: r._ts || parse(r.date).getTime(),
          buy: sr.buy,
          sell: sr.sell,
          mid: sr.mid,
          cashBuy: r.cash_buy,
        });
      }
    }

    if (!pts.length) {
      box.innerHTML = `<div class="chart-empty">Chưa có dữ liệu biểu đồ cho ${esc(bank.name)} (${esc(displayCcy)}) — hãy bấm <b>Tải dữ liệu tỷ giá</b>.</div>`;
      return;
    }

    const W = box.clientWidth || 1000;
    const H = box.clientHeight || 340;
    const m = { l: 74, r: 24, t: 16, b: 32 };
    let tmin = pts[0].t;
    let tmax = pts[pts.length - 1].t;
    if (tmin === tmax) { tmin -= 864e5; tmax += 864e5; }

    let vmin = Infinity;
    let vmax = -Infinity;
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i];
      if (p.buy != null) { if (p.buy < vmin) vmin = p.buy; if (p.buy > vmax) vmax = p.buy; }
      if (p.sell != null) { if (p.sell < vmin) vmin = p.sell; if (p.sell > vmax) vmax = p.sell; }
      if (p.mid != null) { if (p.mid < vmin) vmin = p.mid; if (p.mid > vmax) vmax = p.mid; }
    }
    const padV = (vmax - vmin) * 0.14 || vmax * 0.01 || 1;
    vmin -= padV;
    vmax += padV;
    const yTicks = niceTicks(vmin, vmax, 5);
    vmin = Math.min(vmin, yTicks[0]);
    vmax = Math.max(vmax, yTicks[yTicks.length - 1]);

    const X = (t) => m.l + ((t - tmin) / (tmax - tmin)) * (W - m.l - m.r);
    const Y = (v) => m.t + (1 - (v - vmin) / (vmax - vmin)) * (H - m.t - m.b);

    const spanDays = Math.max(1, Math.round((tmax - tmin) / 864e5));
    const maxXTicks = Math.min(10, Math.max(2, Math.floor((W - m.l - m.r) / 84)));
    const stepDays = Math.max(1, Math.ceil(spanDays / maxXTicks));
    const xTicks = [];
    for (let d = new Date(tmin); d.getTime() <= tmax + 1; d = addDays(d, stepDays)) xTicks.push(d.getTime());

    const pathFor = (key) => {
      let s = "";
      let first = true;
      for (let i = 0; i < pts.length; i++) {
        const v = pts[i][key];
        if (v == null) continue;
        s += `${first ? "M" : "L"}${X(pts[i].t).toFixed(1)},${Y(v).toFixed(1)}`;
        first = false;
      }
      return s;
    };

    let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><g class="axis">`;
    yTicks.forEach((v) => {
      svg += `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}" />`;
      svg += `<text x="${m.l - 10}" y="${Y(v) + 4}" text-anchor="end">${nf(v)}</text>`;
    });
    xTicks.forEach((t) => {
      svg += `<text x="${X(t)}" y="${H - 10}" text-anchor="middle">${fmtShort(iso(new Date(t)))}</text>`;
    });
    svg += `</g>`;

    if (pts.length > 1) {
      svg += `<path class="line-mid" d="${pathFor("mid")}" />`;
      svg += `<path class="line-buy" d="${pathFor("buy")}" />`;
      svg += `<path class="line-sell" d="${pathFor("sell")}" />`;
    }
    if (pts.length <= 35) {
      pts.forEach((p) => {
        if (p.buy != null) svg += `<circle cx="${X(p.t)}" cy="${Y(p.buy)}" r="3" fill="#2563eb" stroke="#fff" stroke-width="1.5" />`;
        if (p.sell != null) svg += `<circle cx="${X(p.t)}" cy="${Y(p.sell)}" r="3" fill="#16a34a" stroke="#fff" stroke-width="1.5" />`;
      });
    }
    svg += `<line class="hover-line hidden" id="hLine" x1="0" x2="0" y1="${m.t}" y2="${H - m.b}" />`;
    svg += `<circle id="hDotBuy" class="hidden" r="4.5" fill="#2563eb" stroke="#fff" stroke-width="2" />`;
    svg += `<circle id="hDotSell" class="hidden" r="4.5" fill="#16a34a" stroke="#fff" stroke-width="2" />`;
    svg += `<rect id="hArea" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent" style="cursor:crosshair" /></svg>`;
    box.innerHTML = svg;

    const hArea = $("#hArea", box);
    const hLine = $("#hLine", box);
    const hDotBuy = $("#hDotBuy", box);
    const hDotSell = $("#hDotSell", box);
    const tip = $("#tooltip");

    let boxRect = null;
    let tipW = 200;
    let lastBest = null;
    let rafId = 0;
    let lastMx = 0;
    let lastMy = 0;

    const findNearest = (tGuess) => {
      let lo = 0;
      let hi = pts.length - 1;
      while (lo < hi) {
        const midIdx = (lo + hi) >> 1;
        if (pts[midIdx].t < tGuess) lo = midIdx + 1;
        else hi = midIdx;
      }
      if (lo > 0 && Math.abs(pts[lo - 1].t - tGuess) < Math.abs(pts[lo].t - tGuess)) return pts[lo - 1];
      return pts[lo];
    };

    const paintHover = () => {
      rafId = 0;
      if (!boxRect) boxRect = box.getBoundingClientRect();
      const mx = ((lastMx - boxRect.left) / (boxRect.width || 1)) * W;
      const tGuess = tmin + ((mx - m.l) / (W - m.l - m.r)) * (tmax - tmin);
      const best = findNearest(tGuess);

      if (best !== lastBest) {
        lastBest = best;
        const x = X(best.t);
        hLine.setAttribute("x1", x);
        hLine.setAttribute("x2", x);
        hLine.classList.remove("hidden");
        if (best.buy != null) {
          hDotBuy.setAttribute("cx", x);
          hDotBuy.setAttribute("cy", Y(best.buy));
          hDotBuy.classList.remove("hidden");
        } else {
          hDotBuy.classList.add("hidden");
        }
        if (best.sell != null) {
          hDotSell.setAttribute("cx", x);
          hDotSell.setAttribute("cy", Y(best.sell));
          hDotSell.classList.remove("hidden");
        } else {
          hDotSell.classList.add("hidden");
        }
        const bLbl = cashMode ? "Mua TM" : "Mua CK";
        const sLbl = cashMode ? "Bán TM" : "Bán CK";
        const extra = (!cashMode && best.cashBuy != null)
          ? `<div class="t-row"><span>Mua TM</span><b>${nf(best.cashBuy)}</b></div>`
          : "";
        tip.innerHTML = `
          <div class="t-head">${best.dmy}</div>
          <div class="t-row"><span>${bLbl}</span><b>${nf(best.buy)}</b></div>
          <div class="t-row"><span>${sLbl}</span><b>${nf(best.sell)}</b></div>
          <div class="t-row"><span>Trung bình</span><b>${nf(best.mid)}</b></div>
          ${extra}
        `;
        tip.classList.add("show");
        tipW = tip.offsetWidth || 200;
      }

      const tx = lastMx + 14;
      const left = tx + tipW > innerWidth ? lastMx - tipW - 14 : tx;
      const top = Math.max(12, lastMy - 24);
      tip.style.transform = `translate3d(${Math.round(left)}px, ${Math.round(top)}px, 0)`;
    };

    hArea.addEventListener("mouseenter", () => {
      boxRect = box.getBoundingClientRect();
    });
    hArea.addEventListener("mousemove", (e) => {
      lastMx = e.clientX;
      lastMy = e.clientY;
      if (!rafId) rafId = requestAnimationFrame(paintHover);
    });
    hArea.addEventListener("mouseleave", () => {
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
      lastBest = null;
      boxRect = null;
      hLine.classList.add("hidden");
      hDotBuy.classList.add("hidden");
      hDotSell.classList.add("hidden");
      tip.classList.remove("show");
    });
  }

  function renderTable() {
    ensureFocusValid();
    $$("#tableMode button").forEach((b) => b.classList.toggle("active", b.dataset.mode === S.tableMode));
    const thead = $("#rateTable thead");
    const tbody = $("#rateTable tbody");
    const bank = getBank(S.focusBankId);
    const bRows = focusBankRows();

    if (S.tableMode === "history") {
      if (!S.selectedBanks.length || !S.selectedCurrencies.length) {
        $("#tableTitle").textContent = "Bảng tỷ giá chi tiết";
        thead.innerHTML = "";
        tbody.innerHTML = `<tr><td class="muted" style="text-align:center;padding:28px">Hãy chọn ngân hàng và ngoại tệ để xem tỷ giá</td></tr>`;
        return;
      }
      const series = currencySeries();
      const displayCcy = currencyDisplayLabel(S.focusCurrency);
      const cashMode = isCashTierSeries(series);
      $("#tableTitle").textContent = `Lịch sử tỷ giá ${displayCcy} — ${bank.name}`;
      thead.innerHTML = `<tr>
        <th>Ngày</th>
        <th class="num">Mua tiền mặt</th>
        <th class="num">Bán tiền mặt</th>
        <th class="num">Mua chuyển khoản</th>
        <th class="num">Bán chuyển khoản</th>
        <th class="num">Tỷ giá trung bình</th>
        <th class="num">Biến động (${cashMode ? "Bán TM" : "Bán CK"})</th>
        <th>Cập nhật</th>
      </tr>`;
      if (!series.length) {
        tbody.innerHTML = `<tr><td colspan="8" class="muted" style="text-align:center;padding:28px">Không có dữ liệu cho ${esc(bank.name)} (${esc(displayCcy)})</td></tr>`;
        return;
      }
      const rowsDesc = series.slice().reverse();
      const parts = new Array(rowsDesc.length);
      for (let i = 0; i < rowsDesc.length; i++) {
        const r = rowsDesc[i];
        const prev = rowsDesc[i + 1];
        const curRate = cashMode ? (r.cash_sell ?? r.transfer_sell) : r.transfer_sell;
        const prevRate = prev ? (cashMode ? (prev.cash_sell ?? prev.transfer_sell) : prev.transfer_sell) : null;
        let deltaHtml = '<span class="delta-flat">—</span>';
        if (prev && curRate != null && prevRate != null) {
          const diff = curRate - prevRate;
          if (Math.abs(diff) < 1e-6) deltaHtml = '<span class="delta-flat">0,00</span>';
          else if (diff > 0) deltaHtml = `<span class="delta-up">+${nf(diff)}</span>`;
          else deltaHtml = `<span class="delta-down">${nf(diff)}</span>`;
        }
        const qt = r.quote_time && r.quote_time.length >= 16 ? r.quote_time.slice(11, 16) : "";
        const qNo = r.quote_no != null ? String(r.quote_no) : "";
        const qInfo = qNo && !qNo.includes(":")
          ? [`#${qNo}`, qt].filter(Boolean).join(" · ")
          : qt || qNo || "Cuối ngày";
        const sr = seriesRates(r, cashMode);
        parts[i] = `<tr>
          <td class="mono">${r._dmy || fmtDate(r.date)}</td>
          <td class="num">${nf(r.cash_buy)}</td>
          <td class="num">${nf(r.cash_sell)}</td>
          <td class="num">${nf(r.transfer_buy)}</td>
          <td class="num"><b>${nf(r.transfer_sell)}</b></td>
          <td class="num">${nf(sr.mid)}</td>
          <td class="num">${deltaHtml}</td>
          <td class="muted">${esc(qInfo)}</td>
        </tr>`;
      }
      tbody.innerHTML = parts.join("");
    } else {
      const latestDate = bRows.reduce((m, r) => (r.date > m ? r.date : m), "");
      $("#tableTitle").textContent = latestDate
        ? `Bảng tất cả ngoại tệ (${bank.name}) — Ngày ${fmtDate(latestDate)}`
        : `Bảng tất cả ngoại tệ (${bank.name})`;
      const dayRows = bRows.filter((r) => r.date === latestDate);
      const order = sortCurrencyCodes(dayRows.map((r) => r.code));
      const rankMap = new Map(order.map((c, idx) => [c, idx]));
      dayRows.sort((a, b) => (rankMap.get(a.code) ?? 999) - (rankMap.get(b.code) ?? 999));
      thead.innerHTML = `<tr>
        <th>Mã NT</th>
        <th>Tên ngoại tệ</th>
        <th class="num">Mua tiền mặt</th>
        <th class="num">Bán tiền mặt</th>
        <th class="num">Mua chuyển khoản</th>
        <th class="num">Bán chuyển khoản</th>
        <th class="num">Tỷ giá trung bình</th>
      </tr>`;
      tbody.innerHTML = dayRows.map((r) => {
        const cashMode = isCashTierSeries([r]);
        const sr = seriesRates(r, cashMode);
        return `<tr>
        <td><span class="code-pill">${esc(r.variant || r.code)}</span></td>
        <td>${esc(r.name)}</td>
        <td class="num">${nf(r.cash_buy)}</td>
        <td class="num">${nf(r.cash_sell)}</td>
        <td class="num">${nf(r.transfer_buy)}</td>
        <td class="num"><b>${nf(r.transfer_sell)}</b></td>
        <td class="num">${nf(sr.mid)}</td>
      </tr>`;
      }).join("");
    }
  }

  function renderAll() {
    ensureFocusValid();
    renderBanks();
    renderCurrencies();
    renderEta();
    const has = S.rows.length > 0;
    const canExport = has && !S.loading && S.selectedBanks.length > 0 && S.selectedCurrencies.length > 0;
    $("#emptyState").classList.toggle("hidden", has);
    $("#dataContent").classList.toggle("hidden", !has);
    $("#exportBtn").disabled = !canExport;
    renderKpis();
    if (has) {
      renderPairSelector();
      renderChart();
      renderTable();
    }
  }

  function setLoading(on, done = 0, total = 0) {
    S.loading = on;
    const btn = $("#fetchBtn");
    btn.classList.toggle("is-loading", on);
    const pct = total ? Math.round((done / total) * 100) : 0;
    $("#fetchBtnLabel").textContent = on
      ? (total ? `Đang tải (${pct}%) · Bấm để dừng` : "Đang kết nối...")
      : "Tải dữ liệu tỷ giá";
    $("#progressStrip").classList.toggle("hidden", !on);
    const validBankCount = S.selectedBanks.filter((id) => getBank(id).available !== false).length || S.selectedBanks.length;
    if (on && total) {
      $("#progressFill").style.width = `${pct}%`;
      $("#progressCount").textContent = `${done} / ${total} lượt (${pct}%)`;
      if (done < total) {
        const elapsedSec = Math.max(0.15, (performance.now() - (S.fetchStartMs || performance.now())) / 1000);
        const perTask = done >= 4 ? elapsedSec / done : 0.08;
        const remainSec = Math.max(1, Math.ceil((total - done) * perTask));
        $("#progressText").textContent = `Đang tải dữ liệu ${validBankCount} ngân hàng · Còn khoảng ~${fmtDuration(remainSec)}`;
      } else {
        $("#progressText").textContent = "Đang hoàn tất tổng hợp dữ liệu...";
      }
    } else if (on) {
      const info = computeEtaInfo();
      $("#progressFill").style.width = "0%";
      $("#progressCount").textContent = info.ok ? `Dự kiến ~${fmtDuration(info.estSec)}` : "";
      $("#progressText").textContent = "Đang kết nối tới cổng tỷ giá ngân hàng...";
    }
    $("#exportBtn").disabled = !S.rows.length || on || !S.selectedBanks.length || !S.selectedCurrencies.length;
  }

  function stopFetch() {
    S.es?.close();
    S.es = null;
    setLoading(false);
    renderAll();
  }

  function startFetch() {
    if (S.loading) {
      stopFetch();
      toast("Đã dừng tải dữ liệu");
      return;
    }
    const validBanks = S.selectedBanks.filter((id) => getBank(id).available !== false);
    if (!validBanks.length) {
      toast("Vui lòng chọn ít nhất một ngân hàng khả dụng", "err");
      return;
    }
    let s = $("#startDate").value;
    let e = $("#endDate").value || s;
    if (!s) return toast("Vui lòng chọn ngày bắt đầu", "err");
    if (e < s) { [s, e] = [e, s]; $("#startDate").value = s; $("#endDate").value = e; }
    const today = todayIso();
    if (e > today) { e = today; $("#endDate").value = e; }
    savePrefs();

    S.rows = [];
    S.fetchStartMs = performance.now();
    const seenPrimary = new Set();
    setLoading(true, 0, 0);

    const qs = new URLSearchParams({ banks: validBanks.join(","), start: s, end: e, gold: "0", cache: "1" });
    const es = new EventSource(`/api/scrape?${qs}`);
    S.es = es;
    let errMsg = "";
    let totalTasks = 0;
    let progRaf = 0;
    let pendingDone = 0;
    let pendingTotal = 0;
    const flushProgress = () => {
      progRaf = 0;
      if (S.loading) setLoading(true, pendingDone, pendingTotal);
    };

    es.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      if (ev.type === "start") {
        totalTasks = ev.total;
        setLoading(true, 0, totalTasks);
      } else if (ev.type === "item") {
        if (ev.status === "ok") {
          const list = ev.fx || [];
          for (let i = 0; i < list.length; i++) {
            const r = list[i];
            const k = `${ev.bank}|${r.date}|${r.code}`;
            if (!seenPrimary.has(k)) {
              seenPrimary.add(k);
              r.bankId = ev.bank;
              r._ts = parse(r.date).getTime();
              r._dmy = fmtDate(r.date);
              S.rows.push(r);
            }
          }
        } else if (ev.status === "error" && !errMsg) {
          errMsg = ev.error || "Lỗi tải dữ liệu";
        }
        pendingDone = ev.done;
        pendingTotal = ev.total || totalTasks;
        if (!progRaf) progRaf = requestAnimationFrame(flushProgress);
      } else if (ev.type === "done") {
        if (progRaf) { cancelAnimationFrame(progRaf); progRaf = 0; }
        es.close();
        S.es = null;
        setLoading(false);
        renderAll();
        if (S.rows.length) {
          const daysCount = new Set(S.rows.map((r) => r.date)).size;
          const bNames = validBanks.map((id) => getBank(id).short).join(", ");
          toast(`Đã tải ${daysCount} ngày giao dịch (${bNames})`, "ok");
        } else if (errMsg) {
          toast(errMsg, "err");
        } else {
          toast("Không có dữ liệu niêm yết trong khoảng thời gian đã chọn");
        }
      }
    };
    es.onerror = () => {
      if (progRaf) { cancelAnimationFrame(progRaf); progRaf = 0; }
      if (!S.loading) return;
      es.close();
      S.es = null;
      setLoading(false);
      renderAll();
      toast("Mất kết nối tới máy chủ cục bộ", "err");
    };
  }

  async function exportWorkbook() {
    if (!S.rows.length) return;
    if (!S.selectedBanks.length) return toast("Vui lòng chọn ít nhất 1 ngân hàng để xuất Excel", "err");
    if (!S.selectedCurrencies.length) return toast("Vui lòng chọn ít nhất 1 ngoại tệ để xuất Excel", "err");
    const banksPayload = S.selectedBanks.map((id) => {
      const b = getBank(id);
      return { id: b.id, short: b.short, name: b.name };
    });
    const btn = $("#exportBtn");
    btn.disabled = true;
    try {
      const res = await fetch("/api/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: "accounting",
          banks: banksPayload,
          currencies: S.selectedCurrencies,
          start: $("#startDate").value,
          end: $("#endDate").value,
          rows: S.rows,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const disp = res.headers.get("Content-Disposition") || "";
      const m = disp.match(/filename="([^"]+)"/);
      const fname = m ? m[1] : `So_112_${banksPayload.map((b) => b.short).join("-")}.xlsx`;
      const blob = await res.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      const sheetCount = banksPayload.length * S.selectedCurrencies.length * 2 + 1;
      toast(`Đã xuất ${fname} (${sheetCount} sheet)`, "ok");
    } catch (e) {
      toast(`Xuất Excel thất bại: ${e.message}`, "err");
    } finally {
      btn.disabled = !S.rows.length || S.loading || !S.selectedBanks.length || !S.selectedCurrencies.length;
    }
  }

  // Events
  $("#fetchBtn").addEventListener("click", startFetch);
  $("#exportBtn").addEventListener("click", exportWorkbook);

  $("#bankMultiBtn").addEventListener("click", () => {
    S.multiBanks = !S.multiBanks;
    if (!S.multiBanks) {
      if (S.selectedBanks.length > 1) {
        S.selectedBanks = [S.selectedBanks.includes(S.focusBankId) ? S.focusBankId : S.selectedBanks[0]];
      } else if (!S.selectedBanks.length) {
        const fallback = S.banks.find((b) => b.available !== false)?.id || "vcb";
        S.selectedBanks = [fallback];
        S.focusBankId = fallback;
      }
    }
    ensureFocusValid();
    savePrefs();
    renderAll();
  });

  $("#curMultiBtn").addEventListener("click", () => {
    S.multiCurrencies = !S.multiCurrencies;
    if (!S.multiCurrencies) {
      if (S.selectedCurrencies.length > 1) {
        S.selectedCurrencies = [S.selectedCurrencies.includes(S.focusCurrency) ? S.focusCurrency : S.selectedCurrencies[0]];
      } else if (!S.selectedCurrencies.length) {
        S.selectedCurrencies = ["USD"];
        S.focusCurrency = "USD";
      }
    }
    ensureFocusValid();
    savePrefs();
    renderAll();
  });

  $("#bankGrid").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-bank]");
    if (!btn) return;
    const id = btn.dataset.bank;
    const b = getBank(id);
    if (b && b.available === false) {
      toast(b.note || `${b.name} tạm thời không truy cập được tự động`, "err");
      return;
    }
    if (e.metaKey || e.ctrlKey) S.multiBanks = true;
    if (!S.multiBanks) {
      // Cho phép unclick về 0 nếu bấm lại đúng ngân hàng đang chọn, hoặc 1-click chuyển ngay
      if (S.selectedBanks.length === 1 && S.selectedBanks[0] === id) {
        S.selectedBanks = [];
      } else {
        S.selectedBanks = [id];
        S.focusBankId = id;
      }
    } else {
      const idx = S.selectedBanks.indexOf(id);
      if (idx >= 0) {
        S.selectedBanks.splice(idx, 1);
      } else {
        S.selectedBanks.push(id);
        S.focusBankId = id;
      }
    }
    ensureFocusValid();
    savePrefs();
    renderAll();
  });

  $("#curPills").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cur]");
    if (!btn) return;
    const ccy = btn.dataset.cur;
    if (e.metaKey || e.ctrlKey) S.multiCurrencies = true;
    if (!S.multiCurrencies) {
      // Cho phép unclick về 0 nếu bấm lại đúng ngoại tệ đang chọn, hoặc 1-click chuyển ngay
      if (S.selectedCurrencies.length === 1 && S.selectedCurrencies[0] === ccy) {
        S.selectedCurrencies = [];
      } else {
        S.selectedCurrencies = [ccy];
        S.focusCurrency = ccy;
      }
    } else {
      const idx = S.selectedCurrencies.indexOf(ccy);
      if (idx >= 0) {
        S.selectedCurrencies.splice(idx, 1);
      } else {
        S.selectedCurrencies.push(ccy);
        S.focusCurrency = ccy;
      }
    }
    ensureFocusValid();
    savePrefs();
    renderCurrencies();
    renderKpis();
    $("#exportBtn").disabled = !S.rows.length || S.loading || !S.selectedBanks.length || !S.selectedCurrencies.length;
    if (S.rows.length) {
      renderPairSelector();
      renderChart();
      renderTable();
    }
  });

  $("#pairSelect").addEventListener("change", (e) => {
    const [bid, ccy] = e.target.value.split("|");
    if (bid && ccy) {
      S.focusBankId = bid;
      S.focusCurrency = ccy;
      savePrefs();
      renderKpis();
      renderChart();
      renderTable();
    }
  });

  $("#quickRanges").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-range]");
    if (!btn) return;
    const [s, en] = quarterBounds(btn.dataset.range);
    $("#startDate").value = s;
    $("#endDate").value = en;
    highlightRangeBtn();
    renderEta();
    savePrefs();
  });

  $("#startDate").addEventListener("change", () => {
    if ($("#endDate").value < $("#startDate").value) $("#endDate").value = $("#startDate").value;
    highlightRangeBtn();
    renderEta();
    savePrefs();
  });
  $("#endDate").addEventListener("change", () => {
    if ($("#endDate").value < $("#startDate").value) $("#startDate").value = $("#endDate").value;
    highlightRangeBtn();
    renderEta();
    savePrefs();
  });

  $("#tableMode").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mode]");
    if (!btn) return;
    S.tableMode = btn.dataset.mode;
    renderTable();
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (S.rows.length) renderChart();
    }, 150);
  });

  // --------------------------------------------------- feedback & bug report --
  const MAX_IMG_BYTES = 5 * 1024 * 1024;
  const ALLOWED_IMG_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];
  const FB_SENDER_KEY = "fxharvest_fb_sender:v1";

  function buildFeedbackContext() {
    const banks = S.selectedBanks.map((id) => getBank(id).name).join(", ") || "Chưa chọn";
    const currencies = S.selectedCurrencies.join(", ") || "Chưa chọn";
    const start = $("#startDate")?.value || "";
    const end = $("#endDate")?.value || start;
    const ua = navigator.userAgent || "";
    const osLabel = /Win/i.test(ua) ? "Windows" : /Mac/i.test(ua) ? "macOS" : /Linux/i.test(ua) ? "Linux" : "Trình duyệt";
    return {
      version: S.appVersion || "1.4.0",
      platform: osLabel,
      banks,
      currencies,
      start,
      end,
      lastError: S.lastError || "",
      timestamp: new Date().toLocaleString("vi-VN"),
    };
  }

  function renderFeedbackContext() {
    // Đính kèm ngữ cảnh âm thầm trong payload gửi đi, không hiển thị trên giao diện
    const el = $("#fbContext");
    if (el) el.innerHTML = "";
  }

  function setFeedbackKind(kind) {
    S.fbKind = kind === "idea" ? "idea" : "bug";
    $$("#fbKindSeg button").forEach((b) => {
      const act = b.dataset.kind === S.fbKind;
      b.classList.toggle("active", act);
      b.setAttribute("aria-selected", String(act));
    });
    $("#fbMessage").placeholder = S.fbKind === "bug"
      ? "Mô tả ngắn vấn đề gặp phải, hoặc dán trực tiếp ảnh chụp màn hình lỗi bên dưới (Ctrl+V)..."
      : "Chia sẻ tính năng bạn muốn bổ sung hoặc điểm cần cải thiện...";
  }

  function showImgAlert(msg) {
    const al = $("#fbImgAlert");
    if (!msg) {
      al.classList.add("hidden");
      al.textContent = "";
      return;
    }
    al.textContent = msg;
    al.classList.remove("hidden");
  }

  function clearFeedbackImage() {
    S.fbImage = null;
    $("#fbFileInput").value = "";
    $("#fbPreview").classList.add("hidden");
    $("#fbDropPrompt").classList.remove("hidden");
    $("#fbPreviewImg").removeAttribute("src");
    showImgAlert("");
  }

  function makeThumbAndBlob(dataUrl) {
    return new Promise((resolve) => {
      const img = new Image();
      img.onload = () => {
        try {
          const maxDim = 720;
          const scale = Math.min(1, maxDim / Math.max(img.width, img.height, 1));
          const w = Math.max(1, Math.round(img.width * scale));
          const h = Math.max(1, Math.round(img.height * scale));
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, w, h);
          const thumbDataUrl = canvas.toDataURL("image/jpeg", 0.66);
          canvas.toBlob((pngBlob) => resolve({ thumbDataUrl, pngBlob }), "image/png");
        } catch {
          resolve({ thumbDataUrl: "", pngBlob: null });
        }
      };
      img.onerror = () => resolve({ thumbDataUrl: "", pngBlob: null });
      img.src = dataUrl;
    });
  }

  async function handleFeedbackFile(file) {
    if (!file) return;
    if (!ALLOWED_IMG_TYPES.includes(file.type)) {
      clearFeedbackImage();
      showImgAlert("Chỉ hỗ trợ tệp ảnh PNG, JPG, WebP hoặc GIF.");
      return;
    }
    if (file.size > MAX_IMG_BYTES) {
      const mb = (file.size / (1024 * 1024)).toFixed(2).replace(".", ",");
      clearFeedbackImage();
      showImgAlert(`Ảnh vượt quá giới hạn 5 MB (${mb} MB). Vui lòng cắt nhỏ vùng lỗi hoặc chọn ảnh dưới 5 MB.`);
      return;
    }
    showImgAlert("");
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("Không đọc được tệp ảnh"));
      reader.readAsDataURL(file);
    }).catch(() => "");
    if (!dataUrl) {
      showImgAlert("Không đọc được tệp ảnh đã chọn.");
      return;
    }
    const { thumbDataUrl, pngBlob } = await makeThumbAndBlob(dataUrl);
    const fname = file.name && file.name !== "image.png"
      ? file.name
      : `anh-chup-man-hinh-${new Date().toTimeString().slice(0, 8).replace(/:/g, "")}.png`;
    S.fbImage = { name: fname, size: file.size, type: file.type, dataUrl, thumbDataUrl, pngBlob };
    $("#fbPreviewImg").src = dataUrl;
    $("#fbPreviewName").textContent = fname;
    $("#fbPreviewSize").textContent = `${(file.size / (1024 * 1024)).toFixed(2).replace(".", ",")} MB / 5 MB`;
    $("#fbDropPrompt").classList.add("hidden");
    $("#fbPreview").classList.remove("hidden");
  }

  async function loadFeedbackConfig() {
    try {
      const res = await fetch("/api/feedback/config");
      if (!res.ok) return;
      const cfg = await res.json();
      $("#fbCfgEmail").value = cfg.support_email || "";
      S.fbHasWebhook = !!cfg.has_teams_webhook;
      $("#fbCfgWebhook").value = "";
      $("#fbCfgWebhookHint").textContent = cfg.has_teams_webhook
        ? `Đã cấu hình Webhook (${cfg.teams_webhook_masked}). Để trống để giữ nguyên.`
        : "Bỏ trống để mở nhanh cửa sổ chat Microsoft Teams.";
    } catch {
      // ignore offline
    }
  }

  function openFeedbackModal(kind = "bug") {
    setFeedbackKind(kind);
    const savedSender = localStorage.getItem(FB_SENDER_KEY) || "";
    if (!$("#fbSender").value && savedSender) $("#fbSender").value = savedSender;
    renderFeedbackContext();
    loadFeedbackConfig();
    $("#feedbackModal").classList.remove("hidden");
    setTimeout(() => $("#fbMessage").focus(), 40);
  }

  function closeFeedbackModal() {
    $("#feedbackModal").classList.add("hidden");
  }

  function setFeedbackSending(channel, on) {
    S.fbSending = on;
    $("#fbOutlookBtn").disabled = on;
    $("#fbTeamsBtn").disabled = on;
    $("#fbOutlookBtn").classList.toggle("is-loading", on && channel === "outlook");
    $("#fbTeamsBtn").classList.toggle("is-loading", on && channel === "teams");
  }

  async function submitFeedback(channel) {
    if (S.fbSending) return;
    const message = $("#fbMessage").value.trim();
    const sender = $("#fbSender").value.trim();
    if (!message && !S.fbImage) {
      toast("Vui lòng nhập mô tả ngắn hoặc đính kèm ảnh chụp màn hình", "err", { reportable: false });
      $("#fbMessage").focus();
      return;
    }
    localStorage.setItem(FB_SENDER_KEY, sender);
    const payload = {
      kind: S.fbKind,
      sender,
      message,
      context: buildFeedbackContext(),
      image: S.fbImage
        ? {
            name: S.fbImage.name,
            dataUrl: S.fbImage.dataUrl,
            thumbDataUrl: S.fbImage.thumbDataUrl,
          }
        : null,
    };

    setFeedbackSending(channel, true);
    try {
      const res = await fetch(`/api/feedback/${channel}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (res.status === 413) showImgAlert(data.error || "Ảnh vượt quá giới hạn 5 MB.");
        throw new Error(data.error || `HTTP ${res.status}`);
      }

      if (channel === "outlook") {
        if (data.opened) {
          toast("Đã mở email nháp trên Outlook (kèm ảnh & thông tin lỗi) — bấm Send để gửi", "ok");
        } else {
          const a = document.createElement("a");
          a.href = data.downloadUrl;
          a.download = data.filename || "FXHarvest_baoloi.eml";
          document.body.appendChild(a);
          a.click();
          a.remove();
          toast("Đã tải tệp email báo lỗi (.eml) — mở bằng Outlook để gửi", "ok");
        }
        $("#fbMessage").value = "";
        clearFeedbackImage();
        closeFeedbackModal();
      } else {
        if (data.mode === "webhook") {
          toast("Đã gửi báo cáo trực tiếp vào kênh Microsoft Teams", "ok");
        } else {
          let copied = false;
          if (data.hasImage && S.fbImage?.pngBlob && navigator.clipboard?.write && window.ClipboardItem) {
            try {
              await navigator.clipboard.write([new ClipboardItem({ "image/png": S.fbImage.pngBlob })]);
              copied = true;
            } catch {
              copied = false;
            }
          }
          window.open(data.teamsUrl, "_blank", "noopener");
          toast(
            copied
              ? "Đã mở Microsoft Teams — nhấn Ctrl+V (⌘V) vào ô chat để dán ảnh vừa chụp"
              : "Đã mở Microsoft Teams kèm nội dung báo cáo",
            "ok"
          );
        }
        $("#fbMessage").value = "";
        clearFeedbackImage();
        closeFeedbackModal();
      }
    } catch (e) {
      toast(`Không gửi được báo cáo: ${e.message}`, "err", { reportable: false });
    } finally {
      setFeedbackSending(channel, false);
    }
  }

  $("#feedbackFab").addEventListener("click", () => openFeedbackModal("bug"));
  $("#fbClose").addEventListener("click", closeFeedbackModal);
  $("#feedbackModal").addEventListener("click", (e) => {
    if (e.target === $("#feedbackModal")) closeFeedbackModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#feedbackModal").classList.contains("hidden")) {
      closeFeedbackModal();
    }
  });
  $("#fbKindSeg").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-kind]");
    if (btn) setFeedbackKind(btn.dataset.kind);
  });

  const dz = $("#fbDropzone");
  dz.addEventListener("click", (e) => {
    if (e.target.closest("#fbRemoveImg")) return;
    $("#fbFileInput").click();
  });
  dz.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && !e.target.closest("#fbRemoveImg")) {
      e.preventDefault();
      $("#fbFileInput").click();
    }
  });
  $("#fbFileInput").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) handleFeedbackFile(f);
  });
  $("#fbRemoveImg").addEventListener("click", (e) => {
    e.stopPropagation();
    clearFeedbackImage();
  });
  ["dragenter", "dragover"].forEach((evName) => {
    dz.addEventListener(evName, (e) => {
      e.preventDefault();
      dz.classList.add("is-drag");
    });
  });
  ["dragleave", "drop"].forEach((evName) => {
    dz.addEventListener(evName, (e) => {
      e.preventDefault();
      dz.classList.remove("is-drag");
    });
  });
  dz.addEventListener("drop", (e) => {
    const f = e.dataTransfer?.files?.[0];
    if (f) handleFeedbackFile(f);
  });

  document.addEventListener("paste", (e) => {
    if ($("#feedbackModal").classList.contains("hidden")) return;
    const items = [...(e.clipboardData?.items || [])];
    const imgItem = items.find((it) => it.type && it.type.startsWith("image/"));
    if (imgItem) {
      e.preventDefault();
      handleFeedbackFile(imgItem.getAsFile());
    }
  });

  $("#fbCfgSave").addEventListener("click", async () => {
    const email = $("#fbCfgEmail").value.trim();
    const webhookRaw = $("#fbCfgWebhook").value.trim();
    const webhookToSend = !webhookRaw && S.fbHasWebhook ? "__KEEP__" : webhookRaw;
    try {
      const res = await fetch("/api/feedback/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ support_email: email, teams_webhook_url: webhookToSend }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      S.fbHasWebhook = !!data.has_teams_webhook;
      $("#fbCfgWebhook").value = "";
      $("#fbCfgWebhookHint").textContent = data.has_teams_webhook
        ? `Đã cấu hình Webhook (${data.teams_webhook_masked}). Để trống để giữ nguyên.`
        : "Bỏ trống để mở nhanh cửa sổ chat Microsoft Teams.";
      toast("Đã lưu cài đặt nơi nhận phản hồi", "ok");
    } catch (e) {
      toast(`Không lưu được cài đặt: ${e.message}`, "err", { reportable: false });
    }
  });

  $("#fbOutlookBtn").addEventListener("click", () => submitFeedback("outlook"));
  $("#fbTeamsBtn").addEventListener("click", () => submitFeedback("teams"));

  // Init
  initDates();
  renderAll();
  setTimeout(dismissBootSplash, 450);
  fetch("/api/health")
    .then((r) => (r.ok ? r.json() : null))
    .then((h) => {
      if (h && h.version) S.appVersion = String(h.version);
    })
    .catch(() => {});
  fetch("/api/banks")
    .then((r) => (r.ok ? r.json() : null))
    .then((banks) => {
      if (Array.isArray(banks) && banks.length) {
        S.banks = banks;
        S.selectedBanks = S.selectedBanks.filter((id) => S.banks.some((b) => b.id === id && b.available !== false));
        if (!S.selectedBanks.length) {
          S.selectedBanks = [S.banks.find((b) => b.available !== false)?.id || "vcb"];
        }
        ensureFocusValid();
        renderBanks();
        renderEta();
      }
    })
    .catch(() => {})
    .finally(() => {
      setTimeout(dismissBootSplash, 140);
    });
})();
