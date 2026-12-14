/* FX Harvest – front-end (vanilla JS, không phụ thuộc thư viện) */
(() => {
  "use strict";

  // ------------------------------------------------------------ helpers --
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pad = (n) => String(n).padStart(2, "0");
  const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const parse = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
  const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const todayStr = () => iso(new Date());
  const WD = ["CN", "T2", "T3", "T4", "T5", "T6", "T7"];
  const fmtDate = (s) => { const d = parse(s); return `${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()}`; };
  const fmtDateShort = (s) => { const d = parse(s); return `${pad(d.getDate())}/${pad(d.getMonth() + 1)}`; };
  const wd = (s) => WD[parse(s).getDay()];
  const nf2 = new Intl.NumberFormat("vi-VN", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
  const nf0 = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 0 });
  const fmt = (v) => (v == null || isNaN(v) ? '<span class="nil">—</span>' : nf2.format(v));
  const fmtPlain = (v) => (v == null || isNaN(v) ? "—" : nf2.format(v));
  const BANK_NAME = { VCB: "Vietcombank", EXIM: "Eximbank" };
  const BANK_COLOR = () => ({
    VCB: getComputedStyle(document.documentElement).getPropertyValue("--vcb").trim(),
    EXIM: getComputedStyle(document.documentElement).getPropertyValue("--exim").trim(),
  });
  // Huy hiệu tiền tệ bằng chữ + màu sinh từ mã (không dùng emoji làm icon)
  const HUE_FIXED = { USD: 142, EUR: 220, GBP: 280, JPY: 0, AUD: 32, SGD: 350, CNY: 12, CAD: 8, CHF: 355, HKD: 330, KRW: 205, THB: 260 };
  const hue = (c) => HUE_FIXED[c] ?? [...c].reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) % 360, 7);
  const curBadge = (c) => `<span class="cur" style="--h:${hue(c)}">${esc(c)}</span>`;
  const GOLD_ICO = '<span class="gold-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M3 19l2.5-7h13L21 19z"/><path d="M7.5 12l1.5-5h6l1.5 5"/></svg></span>';
  const CUR_ORDER = ["USD", "EUR", "GBP", "JPY", "AUD", "SGD", "CAD", "CHF", "CNY", "HKD", "KRW", "THB", "NZD", "TWD"];
  const curRank = (c) => { const i = CUR_ORDER.indexOf(c); return i < 0 ? 100 : i; };
  const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

  function toast(msg, type = "") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.classList.add("out"), 3400);
    setTimeout(() => el.remove(), 3650);
  }

  // -------------------------------------------------------------- state --
  const LS = "fxharvest:v2";
  const saved = (() => { try { return JSON.parse(localStorage.getItem(LS)) || {}; } catch { return {}; } })();

  const S = {
    mode: saved.mode || "single",
    quote: saved.quote || "latest",
    fx: [], gold: [], log: [], status: {},
    days: [], banks: [], running: false, es: null, t0: 0, counts: { ok: 0, empty: 0, error: 0 },
    tab: "table",
    table: { q: "", bank: "", date: "", main: false, cur: new Set(), sort: { key: "date", dir: -1 }, page: 1, size: 100 },
    chart: { cur: "USD", metric: "transfer_sell" },
    cmp: { date: "" },
    pivot: { bank: "VCB", metric: "transfer_sell", delta: true },
    goldF: { date: "" },
    logF: "",
  };

  // ------------------------------------------------------------ form ------
  const form = $("#form");
  const startEl = $("#start"), endEl = $("#end");

  function persist() {
    const st = {
      mode: S.mode, quote: S.quote,
      banks: $$('input[name="bank"]:checked').map((x) => x.value),
      start: startEl.value, end: endEl.value,
      skipWeekend: $("#skipWeekend").checked, gold: $("#gold").checked,
      cache: $("#useCache").checked, brcd: $("#brcd").value,
      theme: document.documentElement.dataset.theme,
    };
    localStorage.setItem(LS, JSON.stringify(st));
  }

  function applySaved() {
    const t = todayStr();
    startEl.max = endEl.max = t;
    startEl.value = saved.start && saved.start <= t ? saved.start : t;
    endEl.value = saved.end && saved.end <= t ? saved.end : t;
    if (saved.banks) $$('input[name="bank"]').forEach((x) => (x.checked = saved.banks.includes(x.value)));
    if (saved.skipWeekend != null) $("#skipWeekend").checked = saved.skipWeekend;
    if (saved.gold != null) $("#gold").checked = saved.gold;
    if (saved.cache != null) $("#useCache").checked = saved.cache;
    if (saved.brcd) $("#brcd").value = saved.brcd;
    const theme = saved.theme || "dark"; // dark-first theo design system
    document.documentElement.dataset.theme = theme;
    setMode(S.mode, false);
    setSeg("#quoteSeg", "quote", S.quote);
  }

  function setSeg(sel, attr, val) {
    $$(`${sel} button`).forEach((b) => b.classList.toggle("active", b.dataset[attr] === val));
  }

  function setMode(m, save = true) {
    S.mode = m;
    setSeg("#modeSeg", "mode", m);
    form.classList.toggle("mode-single", m === "single");
    form.classList.toggle("mode-range", m === "range");
    $("#startCap").textContent = m === "single" ? "Ngày" : "Từ ngày";
    if (m === "range" && endEl.value < startEl.value) endEl.value = startEl.value;
    updateEstimate();
    if (save) persist();
  }

  function selectedBanks() { return $$('input[name="bank"]:checked').map((x) => x.value); }

  function getRange() {
    let s = startEl.value, e = S.mode === "single" ? startEl.value : endEl.value || startEl.value;
    if (e < s) [s, e] = [e, s];
    const t = todayStr();
    if (e > t) e = t;
    return { s, e };
  }

  function countDays() {
    const { s, e } = getRange();
    if (!s) return 0;
    const skip = $("#skipWeekend").checked;
    let n = 0;
    for (let d = parse(s); iso(d) <= e; d = addDays(d, 1)) if (!(skip && (d.getDay() === 0 || d.getDay() === 6))) n++;
    return n;
  }

  function updateEstimate() {
    const n = countDays(), b = selectedBanks().length;
    const calls = n * b;
    const secs = Math.max(1, Math.round((n * b * 0.9) / 6));
    $("#estimate").innerHTML = calls
      ? `<span><b>${n}</b> ngày × <b>${b}</b> ngân hàng</span><span class="muted">≈ ${secs < 60 ? secs + " giây" : Math.round(secs / 60) + " phút"}</span>`
      : `<span class="muted">${b ? "Chọn ngày hợp lệ" : "Hãy chọn ít nhất 1 ngân hàng"}</span>`;
    $("#runBtn").disabled = !calls || S.running || location.protocol === "file:";
    $("#eximOpts").style.display = selectedBanks().includes("exim") ? "" : "none";
    // highlight preset
    $$("#presets .chip").forEach((c) => c.classList.toggle("active", presetMatches(c.dataset.preset)));
  }

  function presetRange(p) {
    const t = new Date(); t.setHours(0, 0, 0, 0);
    const y = t.getFullYear(), m = t.getMonth();
    switch (p) {
      case "today": return { mode: "single", s: iso(t), e: iso(t) };
      case "yesterday": return { mode: "single", s: iso(addDays(t, -1)), e: iso(addDays(t, -1)) };
      case "7": return { mode: "range", s: iso(addDays(t, -6)), e: iso(t) };
      case "30": return { mode: "range", s: iso(addDays(t, -29)), e: iso(t) };
      case "month": return { mode: "range", s: iso(new Date(y, m, 1)), e: iso(t) };
      case "lastmonth": return { mode: "range", s: iso(new Date(y, m - 1, 1)), e: iso(new Date(y, m, 0)) };
      case "quarter": return { mode: "range", s: iso(new Date(y, Math.floor(m / 3) * 3, 1)), e: iso(t) };
      case "ytd": return { mode: "range", s: iso(new Date(y, 0, 1)), e: iso(t) };
    }
  }
  function presetMatches(p) {
    const r = presetRange(p);
    if (!r || r.mode !== S.mode) return false;
    return startEl.value === r.s && (S.mode === "single" || endEl.value === r.e);
  }

  // ------------------------------------------------------------ scraping --
  function resetData() {
    S.fx = []; S.gold = []; S.log = []; S.status = {};
    S.counts = { ok: 0, empty: 0, error: 0 };
    S.table.page = 1; S.table.cur.clear();
  }

  function run() {
    if (S.running) return;
    const banks = selectedBanks();
    const n = countDays();
    if (!banks.length) return toast("Hãy chọn ít nhất một ngân hàng", "err");
    if (!n) return toast("Khoảng ngày không hợp lệ", "err");
    if (n > 800) return toast("Tối đa 800 ngày mỗi lần cào", "err");
    const { s, e } = getRange();
    const qs = new URLSearchParams({
      banks: banks.join(","), start: s, end: e,
      skipWeekend: $("#skipWeekend").checked ? "1" : "0",
      quote: S.quote, gold: $("#gold").checked ? "1" : "0",
      brcd: $("#brcd").value.trim() || "1000",
      cache: $("#useCache").checked ? "1" : "0",
    });
    persist();
    resetData();
    S.running = true; S.done = false; S.t0 = performance.now();
    setRunningUI(true);
    closeSidebar();

    const es = new EventSource(`/api/scrape?${qs}`);
    S.es = es;
    es.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      if (ev.type === "start") onStart(ev);
      else if (ev.type === "item") onItem(ev);
      else if (ev.type === "done") onDone(ev);
    };
    es.onerror = () => {
      if (S.done) return;
      es.close();
      finish();
      toast("Mất kết nối tới máy chủ cục bộ. Server còn chạy không?", "err");
    };
  }

  function stop() {
    if (!S.running) return;
    S.es?.close();
    finish();
    toast(`Đã dừng · lấy được ${S.counts.ok} lượt có dữ liệu`);
  }

  function onStart(ev) {
    S.days = ev.days; S.banks = ev.banks.map((b) => (b === "vcb" ? "VCB" : "EXIM"));
    S.total = ev.total;
    $("#heat").innerHTML = S.days.map((d) => `<span data-d="${d}" class="pending" title="${wd(d)} ${fmtDate(d)}"></span>`).join("");
    $("#mainTitle").textContent = S.days.length === 1 ? `Tỷ giá ngày ${fmtDate(ev.start)}` : `Tỷ giá ${fmtDate(ev.start)} → ${fmtDate(ev.end)}`;
    $("#mainSub").textContent = `${S.banks.map((b) => BANK_NAME[b]).join(" & ")} · ${S.days.length} ngày`;
    updateProgress(0);
  }

  function onItem(ev) {
    const bank = ev.bank === "vcb" ? "VCB" : "EXIM";
    S.status[`${bank}|${ev.date}`] = ev.status;
    S.counts[ev.status]++;
    if (ev.status === "ok") {
      const seen = new Set();
      (ev.fx || []).forEach((r, i) => {
        r.ord = i;
        r.main = !seen.has(r.code);
        seen.add(r.code);
        S.fx.push(r);
      });
      (ev.gold || []).forEach((r, i) => { r.ord = i; S.gold.push(r); });
    }
    let msg = "";
    if (ev.status === "ok") {
      const curCount = new Set((ev.fx || []).map((r) => r.code)).size;
      msg = `${curCount} ngoại tệ`;
      if (ev.quote?.fx) msg += ` · bảng #${ev.quote.fx}/${ev.quote.fx_total}`;
      if (ev.gold?.length) msg += ` · ${ev.gold.length} loại vàng`;
      const qt = ev.fx?.[0]?.quote_time;
      if (qt) msg += ` · cập nhật ${qt.slice(11, 16)}`;
    } else if (ev.status === "empty") msg = "Không niêm yết (ngày nghỉ / chưa có dữ liệu)";
    else msg = ev.error || "Lỗi";
    if (ev.cached) msg += " · bộ nhớ đệm";
    S.log.push({ date: ev.date, bank, status: ev.status, msg });
    paintHeat(ev.date);
    updateProgress(ev.done);
    scheduleRender();
  }

  function onDone(ev) {
    S.done = true;
    S.es?.close();
    finish();
    const rows = S.fx.length;
    if (S.counts.ok) toast(`Hoàn tất trong ${ev.elapsed}s · ${nf0.format(rows)} dòng tỷ giá`, "ok");
    else toast("Không có dữ liệu cho khoảng ngày đã chọn (ngày nghỉ?)");
  }

  function finish() {
    S.running = false;
    setRunningUI(false);
    $$("#heat span.pending").forEach((x) => x.classList.remove("pending"));
    renderAll();
  }

  function setRunningUI(on) {
    $("#runBtn").classList.toggle("hidden", on);
    $("#stopBtn").classList.toggle("hidden", !on);
    $("#progress").classList.remove("hidden");
    $("#progress").classList.toggle("running", on);
    updateEstimate();
  }

  function updateProgress(done) {
    const total = S.total || 1;
    const pct = (done / total) * 100;
    $("#barFill").style.transform = `scaleX(${pct / 100})`;
    $("#progText").textContent = `${done} / ${total} lượt · ${Math.round(pct)}%`;
    const el = (performance.now() - S.t0) / 1000;
    const eta = done ? (el / done) * (total - done) : 0;
    $("#progEta").textContent = S.running && done < total ? (done ? `còn ~${Math.ceil(eta)}s` : "đang kết nối…") : `${el.toFixed(1)}s`;
    $("#cOk").textContent = S.counts.ok; $("#cEmpty").textContent = S.counts.empty; $("#cErr").textContent = S.counts.error;
  }

  function paintHeat(d) {
    const cell = $(`#heat span[data-d="${d}"]`);
    if (!cell) return;
    const st = S.banks.map((b) => S.status[`${b}|${d}`]);
    const done = st.filter(Boolean);
    let cls = "pending";
    if (done.length === st.length) {
      const ok = st.filter((x) => x === "ok").length;
      if (ok === st.length) cls = "ok";
      else if (ok) cls = "partial";
      else if (st.includes("error")) cls = "error";
      else cls = "empty";
    }
    cell.className = cls;
    cell.title = `${wd(d)} ${fmtDate(d)}\n` + S.banks.map((b) => `${b}: ${{ ok: "có dữ liệu", empty: "nghỉ", error: "lỗi" }[S.status[`${b}|${d}`]] || "đang tải"}`).join("\n");
  }

  let rafPending = false, lastRender = 0;
  function scheduleRender() {
    if (rafPending) return;
    rafPending = true;
    const wait = Math.max(0, 300 - (performance.now() - lastRender));
    setTimeout(() => requestAnimationFrame(() => { rafPending = false; lastRender = performance.now(); renderAll(); }), wait);
  }

  // ------------------------------------------------------------- derived --
  const mainRows = () => S.fx.filter((r) => r.main);
  const datesWithData = () => [...new Set(S.fx.map((r) => r.date).concat(S.gold.map((r) => r.date)))].sort();
  const currencies = () => {
    const m = new Map();
    S.fx.forEach((r) => { if (!m.has(r.code)) m.set(r.code, r.name); });
    return [...m.entries()].sort((a, b) => curRank(a[0]) - curRank(b[0]) || a[0].localeCompare(b[0]));
  };

  // ------------------------------------------------------------- render ---
  function renderAll() {
    const has = S.fx.length || S.gold.length || S.log.length;
    $("#view").classList.toggle("has-data", !!has);
    $("#xlsxBtn").disabled = !(S.fx.length || S.gold.length);
    $("#csvBtn").disabled = !(S.fx.length || S.gold.length);
    $("#tcTable").textContent = S.fx.length ? nf0.format(S.fx.length) : "";
    $("#tcGold").textContent = S.gold.length ? nf0.format(S.gold.length) : "";
    $("#tcLog").textContent = S.log.length || "";
    $$('#tabs button[data-tab="gold"]').forEach((b) => (b.style.display = S.gold.length || S.banks.includes("EXIM") ? "" : "none"));
    syncSelects();
    renderKpis();
    renderTab();
  }

  function renderTab() {
    $$(".pane").forEach((p) => p.classList.toggle("active", p.dataset.pane === S.tab));
    $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === S.tab));
    ({ table: renderTable, chart: renderChart, compare: renderCompare, pivot: renderPivot, gold: renderGold, log: renderLog })[S.tab]?.();
  }

  function fillSelect(sel, opts, keep, allLabel) {
    const el = $(sel);
    const cur = keep ?? el.value;
    const html = (allLabel ? `<option value="">${allLabel}</option>` : "") + opts.map(([v, t]) => `<option value="${esc(v)}">${esc(t)}</option>`).join("");
    if (el._html !== html) { el.innerHTML = html; el._html = html; }
    if ([...el.options].some((o) => o.value === cur)) el.value = cur;
    return el.value;
  }

  function syncSelects() {
    const ds = datesWithData().slice().reverse();
    const dOpts = ds.map((d) => [d, `${wd(d)}, ${fmtDate(d)}`]);
    S.table.date = fillSelect("#fDate", dOpts, S.table.date, "Tất cả ngày");
    S.goldF.date = fillSelect("#gDate", [...new Set(S.gold.map((r) => r.date))].sort().reverse().map((d) => [d, `${wd(d)}, ${fmtDate(d)}`]), S.goldF.date, "Tất cả ngày");
    if (!S.cmp.date || !ds.includes(S.cmp.date)) S.cmp.date = ds[0] || "";
    S.cmp.date = fillSelect("#cmpDate", dOpts, S.cmp.date);
    const curs = currencies();
    if (curs.length && !curs.some(([c]) => c === S.chart.cur)) S.chart.cur = curs[0][0];
    S.chart.cur = fillSelect("#cCur", curs.map(([c, n]) => [c, `${c} · ${n}`]), S.chart.cur);
    // pivot bank availability
    $$("#pBank button").forEach((b) => (b.disabled = !S.fx.some((r) => r.bank === b.dataset.b)));
    if (!S.fx.some((r) => r.bank === S.pivot.bank)) { const any = S.fx[0]?.bank; if (any) S.pivot.bank = any; }
    setSeg("#pBank", "b", S.pivot.bank);
  }

  // KPIs
  function spark(values, color) {
    const v = values.filter((x) => x != null);
    if (v.length < 2) return "";
    const min = Math.min(...v), max = Math.max(...v), rng = max - min || 1;
    const pts = v.map((y, i) => `${(i / (v.length - 1)) * 80},${28 - ((y - min) / rng) * 26}`).join(" ");
    return `<svg class="spark" viewBox="0 0 80 30"><polyline points="${pts}" stroke="${color}" stroke-width="1.8" fill="none"/></svg>`;
  }
  function deltaHtml(a, b, pct = true) {
    if (a == null || b == null) return "";
    const d = b - a;
    const cls = Math.abs(d) < 1e-9 ? "flat" : d > 0 ? "up" : "down";
    const sign = d > 0 ? "+" : "";
    return `<span class="delta ${cls}">${sign}${nf2.format(d)}${pct && a ? ` (${sign}${((d / a) * 100).toFixed(2)}%)` : ""}</span>`;
  }
  function renderKpis() {
    if (!S.fx.length && !S.gold.length) { $("#kpis").innerHTML = ""; return; }
    const colors = BANK_COLOR();
    const dates = datesWithData();
    let html = `
      <div class="kpi" style="--c:var(--accent)">
        <div class="k-label">Ngày có niêm yết</div>
        <div class="k-value">${dates.length}<span class="k-unit"> / ${S.days.length} ngày</span></div>
        <div class="k-sub">${nf0.format(S.fx.length)} dòng tỷ giá${S.gold.length ? ` · ${S.gold.length} giá vàng` : ""}</div>
      </div>`;
    const curKpi = "USD";
    for (const b of S.banks) {
      const rows = mainRows().filter((r) => r.bank === b && r.code === curKpi).sort((x, y) => x.date.localeCompare(y.date));
      if (!rows.length) continue;
      const first = rows[0], last = rows[rows.length - 1];
      html += `
        <div class="kpi" style="--c:${colors[b]}">
          <div class="k-label"><span class="bank-tag ${b}">${b}</span> USD · bán ra</div>
          <div class="k-row"><div class="k-value">${fmtPlain(last.transfer_sell)}</div>${spark(rows.map((r) => r.transfer_sell), colors[b])}</div>
          <div class="k-sub">${rows.length > 1 ? deltaHtml(first.transfer_sell, last.transfer_sell) + " so với " + fmtDateShort(first.date) : `Mua CK ${fmtPlain(last.transfer_buy)}`}</div>
        </div>`;
    }
    // spread VCB vs EXIM on latest common date
    if (S.banks.length === 2) {
      const m = mainRows().filter((r) => r.code === curKpi);
      const common = [...new Set(m.filter((r) => r.bank === "VCB").map((r) => r.date))].filter((d) => m.some((r) => r.bank === "EXIM" && r.date === d)).sort();
      if (common.length) {
        const d = common[common.length - 1];
        const v = m.find((r) => r.bank === "VCB" && r.date === d), e = m.find((r) => r.bank === "EXIM" && r.date === d);
        const diff = (e.transfer_sell ?? 0) - (v.transfer_sell ?? 0);
        const cheaper = diff < 0 ? "EXIM" : diff > 0 ? "VCB" : null;
        html += `
          <div class="kpi" style="--c:var(--warn)">
            <div class="k-label">Chênh lệch USD bán · ${fmtDateShort(d)}</div>
            <div class="k-value">${nf2.format(Math.abs(diff))} <span class="k-unit">VND</span></div>
            <div class="k-sub">${cheaper ? `Mua USD rẻ hơn tại <span class="bank-tag ${cheaper}">${cheaper}</span>` : "Bằng nhau"}</div>
          </div>`;
      }
    }
    $("#kpis").innerHTML = html;
  }

  // ---------------------------------------------------------- table view --
  const FX_COLS = [
    { key: "date", label: "Ngày", sort: true },
    { key: "bank", label: "Ngân hàng", sort: true },
    { key: "code", label: "Mã", sort: true },
    { key: "name", label: "Tên / loại" },
    { key: "cash_buy", label: "Mua TM", title: "Mua tiền mặt", num: true, sort: true },
    { key: "transfer_buy", label: "Mua CK", title: "Mua chuyển khoản", num: true, sort: true },
    { key: "transfer_sell", label: "Bán CK", title: "Bán chuyển khoản", num: true, sort: true },
    { key: "cash_sell", label: "Bán TM", title: "Bán tiền mặt", num: true, sort: true },
    { key: "quote_time", label: "Giờ", title: "Giờ niêm yết · số bảng", sort: true },
  ];

  function filteredFx() {
    const t = S.table;
    const q = t.q.trim().toLowerCase();
    let rows = S.fx.filter((r) =>
      (!t.bank || r.bank === t.bank) &&
      (!t.date || r.date === t.date) &&
      (!t.main || r.main) &&
      (!t.cur.size || t.cur.has(r.code)) &&
      (!q || r.code.toLowerCase().includes(q) || r.name.toLowerCase().includes(q) || (r.variant || "").toLowerCase().includes(q))
    );
    const { key, dir } = t.sort;
    rows.sort((a, b) => {
      let x = a[key], y = b[key];
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      const c = typeof x === "number" ? x - y : String(x).localeCompare(String(y));
      if (c) return c * dir;
      return a.date === b.date ? (a.bank.localeCompare(b.bank) || a.ord - b.ord) : b.date.localeCompare(a.date);
    });
    return rows;
  }

  function renderTable() {
    const t = S.table;
    // currency chips
    const curs = currencies();
    $("#curChips").innerHTML = curs.length > 1
      ? curs.map(([c]) => `<button type="button" class="chip ${t.cur.has(c) ? "active" : ""}" data-cur="${c}" aria-pressed="${t.cur.has(c)}">${c}</button>`).join("") +
        (t.cur.size ? `<button type="button" class="chip ghost" data-cur="__clear">Bỏ lọc ×</button>` : "")
      : "";

    const thead = $("#fxTable thead");
    thead.innerHTML = "<tr>" + FX_COLS.map((c) => {
      const sorted = t.sort.key === c.key;
      return `<th class="${c.num ? "num" : ""} ${c.sort ? "sortable" : ""} ${sorted ? "sorted" : ""}" data-k="${c.key}"${c.title ? ` title="${c.title}"` : ""}>${c.label}${c.sort ? `<span class="arrow">${sorted ? (t.sort.dir > 0 ? "▲" : "▼") : "↕"}</span>` : ""}</th>`;
    }).join("") + "</tr>";

    const rows = filteredFx();
    const pages = Math.max(1, Math.ceil(rows.length / t.size));
    if (t.page > pages) t.page = pages;
    const slice = rows.slice((t.page - 1) * t.size, t.page * t.size);
    const tbody = $("#fxTable tbody");
    if (!rows.length) {
      tbody.innerHTML = S.running && !S.fx.length
        ? Array.from({ length: 8 }, () => `<tr class="skel">${FX_COLS.map(() => "<td><span></span></td>").join("")}</tr>`).join("")
        : `<tr><td colspan="${FX_COLS.length}" style="text-align:center;padding:40px" class="muted">Không có dòng nào khớp bộ lọc</td></tr>`;
    } else {
      let prev = null;
      tbody.innerHTML = slice.map((r) => {
        const grp = t.sort.key === "date" && prev && prev !== r.date ? "group-start" : "";
        prev = r.date;
        const name = r.variant && r.variant !== r.code ? `${esc(r.name)} <span class="dim">· ${esc(r.variant)}</span>` : esc(r.name);
        return `<tr class="${grp}">
          <td class="date"><span class="dim">${wd(r.date)}</span> ${fmtDate(r.date)}</td>
          <td><span class="bank-tag ${r.bank}">${r.bank}</span></td>
          <td title="${esc(r.name)}${r.variant && r.variant !== r.code ? " · " + esc(r.variant) : ""}">${curBadge(r.code)}</td>
          <td class="name" title="${esc(r.name)}">${name}</td>
          <td class="num">${fmt(r.cash_buy)}</td>
          <td class="num">${fmt(r.transfer_buy)}</td>
          <td class="num">${fmt(r.transfer_sell)}</td>
          <td class="num">${fmt(r.bank === "VCB" ? null : r.cash_sell)}</td>
          <td class="dim">${r.quote_time ? esc(r.quote_time.slice(11, 16)) + (r.quote_no ? ` · #${r.quote_no}` : "") : ""}</td>
        </tr>`;
      }).join("");
    }

    // pager
    const from = rows.length ? (t.page - 1) * t.size + 1 : 0, to = Math.min(rows.length, t.page * t.size);
    let pg = "";
    if (pages > 1) {
      const nums = new Set([1, pages, t.page - 1, t.page, t.page + 1].filter((x) => x >= 1 && x <= pages));
      let last = 0;
      pg += `<button data-p="${t.page - 1}" ${t.page === 1 ? "disabled" : ""}>‹</button>`;
      [...nums].sort((a, b) => a - b).forEach((n) => {
        if (n - last > 1) pg += `<span class="muted">…</span>`;
        pg += `<button data-p="${n}" class="${n === t.page ? "active" : ""}">${n}</button>`;
        last = n;
      });
      pg += `<button data-p="${t.page + 1}" ${t.page === pages ? "disabled" : ""}>›</button>`;
    }
    $("#pager").innerHTML = `<span>Hiển thị <b>${from}–${to}</b> / ${nf0.format(rows.length)} dòng</span><div class="pg">${pg}</div>`;
  }

  // ---------------------------------------------------------- chart view --
  function renderChart() {
    const box = $("#chartBox");
    const { cur, metric } = S.chart;
    setSeg("#cMetric", "m", metric);
    const colors = BANK_COLOR();
    const series = S.banks.map((b, i) => ({
      bank: b,
      color: colors[b],
      dash: i ? "7 5" : "",
      pts: mainRows().filter((r) => r.bank === b && r.code === cur && r[metric] != null)
        .map((r) => ({ d: r.date, t: parse(r.date).getTime(), v: r[metric] }))
        .sort((a, b) => a.t - b.t),
    })).filter((s) => s.pts.length);

    $("#cLegend").innerHTML = series.map((s) => `<span><svg viewBox="0 0 26 10" aria-hidden="true"><line x1="1" y1="5" x2="25" y2="5" stroke="${s.color}" stroke-width="2.5" stroke-dasharray="${s.dash}"/></svg>${BANK_NAME[s.bank]}</span>`).join("");
    if (!series.length) {
      box.innerHTML = `<div class="chart-empty">Chưa có dữ liệu cho ${esc(cur)} ở chỉ số này</div>`;
      $("#chartStats").innerHTML = "";
      return;
    }

    const W = box.clientWidth || 800, H = box.clientHeight || 380;
    const m = { l: 72, r: 56, t: 14, b: 34 };
    const all = series.flatMap((s) => s.pts);
    let tmin = Math.min(...all.map((p) => p.t)), tmax = Math.max(...all.map((p) => p.t));
    if (tmin === tmax) { tmin -= 864e5; tmax += 864e5; }
    let vmin = Math.min(...all.map((p) => p.v)), vmax = Math.max(...all.map((p) => p.v));
    const padv = (vmax - vmin) * 0.12 || vmax * 0.01 || 1;
    vmin -= padv; vmax += padv;
    const ticks = niceTicks(vmin, vmax, 5);
    vmin = Math.min(vmin, ticks[0]); vmax = Math.max(vmax, ticks[ticks.length - 1]);
    const X = (t) => m.l + ((t - tmin) / (tmax - tmin)) * (W - m.l - m.r);
    const Y = (v) => m.t + (1 - (v - vmin) / (vmax - vmin)) * (H - m.t - m.b);

    // x ticks: theo ngày nguyên, không trùng nhãn
    const spanDays = Math.round((tmax - tmin) / 864e5);
    const maxTicks = Math.min(10, Math.max(2, Math.floor((W - m.l - m.r) / 80)));
    const stepDays = Math.max(1, Math.ceil(spanDays / maxTicks));
    const xt = [];
    for (let d = new Date(tmin); d.getTime() <= tmax + 1; d = addDays(d, stepDays)) xt.push(d.getTime());

    let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><defs>`;
    series.forEach((s, i) => {
      svg += `<linearGradient id="ga${i}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${s.color}" stop-opacity=".18"/><stop offset="1" stop-color="${s.color}" stop-opacity="0"/></linearGradient>`;
    });
    svg += `</defs><g class="axis">`;
    ticks.forEach((v) => {
      svg += `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${m.l - 10}" y="${Y(v) + 4}" text-anchor="end">${nf2.format(v)}</text>`;
    });
    xt.forEach((t) => {
      const d = new Date(t);
      const lbl = spanDays > 400 ? `${pad(d.getMonth() + 1)}/${d.getFullYear()}` : `${pad(d.getDate())}/${pad(d.getMonth() + 1)}`;
      svg += `<text x="${X(t)}" y="${H - 10}" text-anchor="middle">${lbl}</text>`;
    });
    svg += `</g>`;
    series.forEach((s, i) => {
      const line = s.pts.map((p, j) => `${j ? "L" : "M"}${X(p.t).toFixed(1)},${Y(p.v).toFixed(1)}`).join("");
      if (s.pts.length > 1) {
        svg += `<path class="area" fill="url(#ga${i})" d="${line}L${X(s.pts[s.pts.length - 1].t)},${H - m.b}L${X(s.pts[0].t)},${H - m.b}Z"/>`;
        svg += `<path class="series" stroke="${s.color}" stroke-dasharray="${s.dash}" d="${line}"/>`;
      }
      const lp = s.pts[s.pts.length - 1];
      svg += `<text class="end-label" x="${X(lp.t) + 8}" y="${Y(lp.v) + 4 + (i ? 10 : -4)}" fill="${s.color}">${s.bank}</text>`;
      if (s.pts.length <= 40) s.pts.forEach((p) => (svg += `<circle class="pt" cx="${X(p.t)}" cy="${Y(p.v)}" r="3.5" fill="${s.color}"/>`));
    });
    svg += `<line class="hover-line" id="hl" x1="0" x2="0" y1="${m.t}" y2="${H - m.b}" style="display:none"/><g id="hpts"></g>`;
    svg += `<rect id="hov" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/></svg>`;
    box.innerHTML = svg;
    box.setAttribute("role", "img");
    box.setAttribute("aria-label", `Biểu đồ ${cur} ` + series.map((s) => `${BANK_NAME[s.bank]}: ${s.pts.length} phiên, mới nhất ${nf2.format(s.pts[s.pts.length - 1].v)}`).join("; "));

    // hover
    const allT = [...new Set(all.map((p) => p.t))].sort((a, b) => a - b);
    const hov = $("#hov", box), hl = $("#hl", box), hp = $("#hpts", box), tip = $("#tip");
    hov.addEventListener("mousemove", (e) => {
      const rect = box.getBoundingClientRect();
      const mx = ((e.clientX - rect.left) / rect.width) * W;
      const t = tmin + ((mx - m.l) / (W - m.l - m.r)) * (tmax - tmin);
      let best = allT[0];
      for (const x of allT) if (Math.abs(x - t) < Math.abs(best - t)) best = x;
      const x = X(best);
      hl.setAttribute("x1", x); hl.setAttribute("x2", x); hl.style.display = "";
      const ds = iso(new Date(best));
      let rows = "", pts = "";
      series.forEach((s) => {
        const p = s.pts.find((q) => q.t === best);
        if (p) {
          pts += `<circle cx="${x}" cy="${Y(p.v)}" r="5" fill="${s.color}" stroke="var(--panel)" stroke-width="2"/>`;
          rows += `<div class="t-row"><span><i style="background:${s.color}"></i>${s.bank}</span><b>${nf2.format(p.v)}</b></div>`;
        }
      });
      const vals = series.map((s) => s.pts.find((q) => q.t === best)?.v).filter((v) => v != null);
      if (vals.length === 2) rows += `<div class="t-row" style="opacity:.7"><span>Chênh</span><b>${nf2.format(Math.abs(vals[0] - vals[1]))}</b></div>`;
      hp.innerHTML = pts;
      tip.innerHTML = `<div class="t-date">${wd(ds)}, ${fmtDate(ds)}</div>${rows}`;
      tip.classList.add("show");
      const tx = e.clientX + 16, tw = tip.offsetWidth;
      tip.style.left = (tx + tw > innerWidth ? e.clientX - tw - 16 : tx) + "px";
      tip.style.top = e.clientY - 20 + "px";
    });
    hov.addEventListener("mouseleave", () => { hl.style.display = "none"; hp.innerHTML = ""; tip.classList.remove("show"); });

    // stats
    $("#chartStats").innerHTML = series.map((s) => {
      const v = s.pts.map((p) => p.v);
      const min = Math.min(...v), max = Math.max(...v), avg = v.reduce((a, b) => a + b, 0) / v.length;
      const minD = s.pts[v.indexOf(min)].d, maxD = s.pts[v.indexOf(max)].d;
      return `<div class="cs-card">
        <h4><span class="bank-tag ${s.bank}">${s.bank}</span> ${curBadge(cur)} ${s.pts.length} phiên ${s.pts.length > 1 ? deltaHtml(v[0], v[v.length - 1]) : ""}</h4>
        <div class="cs-grid">
          <div>Mới nhất<b>${nf2.format(v[v.length - 1])}</b></div>
          <div>Thấp nhất<b>${nf2.format(min)}</b><span>${fmtDateShort(minD)}</span></div>
          <div>Cao nhất<b>${nf2.format(max)}</b><span>${fmtDateShort(maxD)}</span></div>
          <div>Trung bình<b>${nf2.format(avg)}</b></div>
        </div></div>`;
    }).join("");
  }

  function niceTicks(min, max, n) {
    const span = max - min;
    const step0 = span / n;
    const mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const err = step0 / mag;
    const step = (err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1) * mag;
    const out = [];
    for (let v = Math.floor(min / step) * step; v <= max + step * 0.5; v += step) out.push(+v.toFixed(10));
    return out;
  }

  // -------------------------------------------------------- compare view --
  function renderCompare() {
    const thead = $("#cmpTable thead"), tbody = $("#cmpTable tbody");
    if (!(S.banks.includes("VCB") && S.banks.includes("EXIM"))) {
      thead.innerHTML = "";
      tbody.innerHTML = `<tr><td style="text-align:center;padding:48px" class="muted">Hãy chọn <b>cả hai</b> ngân hàng rồi cào lại để so sánh.</td></tr>`;
      return;
    }
    const d = S.cmp.date;
    const rows = mainRows().filter((r) => r.date === d);
    const V = new Map(rows.filter((r) => r.bank === "VCB").map((r) => [r.code, r]));
    const E = new Map(rows.filter((r) => r.bank === "EXIM").map((r) => [r.code, r]));
    const codes = [...new Set([...V.keys(), ...E.keys()])].sort((a, b) => curRank(a) - curRank(b) || a.localeCompare(b));
    const metrics = [["cash_buy", "Mua tiền mặt", 1], ["transfer_buy", "Mua chuyển khoản", 1], ["transfer_sell", "Bán ra (CK)", -1]];
    thead.innerHTML = `<tr><th rowspan="2">Tiền tệ</th>${metrics.map(([, l]) => `<th colspan="3" class="grp">${l}</th>`).join("")}</tr>
      <tr>${metrics.map(() => `<th class="num sub-th bl">VCB</th><th class="num sub-th">EIB</th><th class="num sub-th">Chênh</th>`).join("")}</tr>`;
    if (!codes.length) { tbody.innerHTML = `<tr><td colspan="10" class="muted" style="text-align:center;padding:40px">Không có dữ liệu ngày này</td></tr>`; return; }
    tbody.innerHTML = codes.map((c) => {
      const v = V.get(c), e = E.get(c);
      const name = (v || e).name;
      const cells = metrics.map(([k, , better]) => {
        const a = v?.[k], b = e?.[k];
        let ca = "", cb = "", diff = "";
        if (a != null && b != null) {
          if (a !== b) { const aBetter = better > 0 ? a > b : a < b; ca = aBetter ? "better" : ""; cb = aBetter ? "" : "better"; }
          const dd = b - a;
          diff = `<span class="${dd > 0 ? "diff-pos" : dd < 0 ? "diff-neg" : ""}">${dd > 0 ? "+" : ""}${nf2.format(dd)}</span>`;
        }
        return `<td class="num bl ${ca}">${fmt(a)}</td><td class="num ${cb}">${fmt(b)}</td><td class="num">${diff || '<span class="nil">—</span>'}</td>`;
      }).join("");
      return `<tr><td class="cur-col"><span class="cur-row">${curBadge(c)}<span class="dim">${esc(name)}</span></span></td>${cells}</tr>`;
    }).join("");
  }

  // ---------------------------------------------------------- pivot view --
  function renderPivot() {
    const { bank, metric, delta } = S.pivot;
    $("#pMetric").value = metric; $("#pDelta").checked = delta;
    const rows = mainRows().filter((r) => r.bank === bank);
    const codes = [...new Set(rows.map((r) => r.code))].sort((a, b) => curRank(a) - curRank(b) || a.localeCompare(b));
    const dates = [...new Set(rows.map((r) => r.date))].sort();
    const map = new Map(rows.map((r) => [`${r.date}|${r.code}`, r[metric]]));
    $("#pivotTable thead").innerHTML = `<tr><th>Ngày</th>${codes.map((c) => `<th class="num">${esc(c)}</th>`).join("")}</tr>`;
    if (!dates.length) { $("#pivotTable tbody").innerHTML = `<tr><td class="muted" style="padding:40px;text-align:center">Chưa có dữ liệu ${BANK_NAME[bank]}</td></tr>`; return; }
    const html = [];
    for (let i = dates.length - 1; i >= 0; i--) {
      const d = dates[i], p = dates[i - 1];
      html.push(`<tr><td><span class="dim">${wd(d)}</span> ${fmtDate(d)}</td>${codes.map((c) => {
        const v = map.get(`${d}|${c}`), pv = p ? map.get(`${p}|${c}`) : null;
        let cls = "";
        if (delta && v != null && pv != null && v !== pv) cls = v > pv ? "up" : "down";
        const t = pv != null && v != null ? ` title="${v - pv >= 0 ? "+" : ""}${nf2.format(v - pv)} so với phiên trước"` : "";
        return `<td class="num ${cls}"${t}>${fmt(v)}</td>`;
      }).join("")}</tr>`);
    }
    $("#pivotTable tbody").innerHTML = html.join("");
  }

  // ----------------------------------------------------------- gold view --
  function renderGold() {
    const rows = S.gold.filter((r) => !S.goldF.date || r.date === S.goldF.date).sort((a, b) => b.date.localeCompare(a.date) || a.ord - b.ord);
    $("#goldTable thead").innerHTML = `<tr><th>Ngày</th><th>Loại vàng</th><th class="num">Mua tiền mặt</th><th class="num">Mua chuyển khoản</th><th class="num">Bán chuyển khoản</th><th class="num">Bán tiền mặt</th><th>Cập nhật</th></tr>`;
    $("#goldTable tbody").innerHTML = rows.length ? rows.map((r) => `<tr>
        <td><span class="dim">${wd(r.date)}</span> ${fmtDate(r.date)}</td>
        <td class="name" style="max-width:520px;white-space:normal" title="${esc(r.name)}"><span class="cur-row">${GOLD_ICO}<span>${esc(r.name)}</span></span></td>
        <td class="num">${fmt(r.cash_buy)}</td><td class="num">${fmt(r.transfer_buy)}</td>
        <td class="num">${fmt(r.transfer_sell)}</td><td class="num">${fmt(r.cash_sell)}</td>
        <td class="dim">${r.quote_time ? esc(r.quote_time.slice(11, 16)) + (r.quote_no ? ` · #${r.quote_no}` : "") : ""}</td></tr>`).join("")
      : `<tr><td colspan="7" class="muted" style="text-align:center;padding:40px">Chưa có giá vàng (chỉ Eximbank, bật “Lấy kèm giá vàng”)</td></tr>`;
  }

  // ------------------------------------------------------------ log view --
  function renderLog() {
    setSeg("#logFilter", "f", S.logF);
    const rows = S.log.filter((l) => !S.logF || l.status === S.logF).slice().sort((a, b) => b.date.localeCompare(a.date) || a.bank.localeCompare(b.bank));
    const label = { ok: "OK", empty: "NGHỈ", error: "LỖI" };
    $("#log").innerHTML = rows.length ? rows.map((l) => `<div class="log-row ${l.status}">
        <span>${fmtDate(l.date)}</span><span class="bank-tag ${l.bank}">${l.bank}</span>
        <span class="st">● ${label[l.status]}</span><span class="msg" title="${esc(l.msg)}">${esc(l.msg)}</span></div>`).join("")
      : `<div class="log-row"><span class="muted" style="grid-column:1/-1;text-align:center;padding:20px">Trống</span></div>`;
  }

  // -------------------------------------------------------------- export --
  const rangeTag = () => {
    const ds = S.days.length ? [S.days[0], S.days[S.days.length - 1]] : [todayStr(), todayStr()];
    return ds[0] === ds[1] ? ds[0].replaceAll("-", "") : `${ds[0].replaceAll("-", "")}_${ds[1].replaceAll("-", "")}`;
  };
  const XL_FX_COLS = [
    { key: "date", label: "Ngày", width: 12 }, { key: "bank", label: "Ngân hàng", width: 11 },
    { key: "code", label: "Mã", width: 8 }, { key: "name", label: "Tên", width: 28 }, { key: "variant", label: "Loại", width: 16 },
    { key: "cash_buy", label: "Mua tiền mặt", num: true, width: 15 }, { key: "transfer_buy", label: "Mua chuyển khoản", num: true, width: 17 },
    { key: "transfer_sell", label: "Bán chuyển khoản", num: true, width: 17 }, { key: "cash_sell", label: "Bán tiền mặt", num: true, width: 15 },
    { key: "quote_no", label: "Bảng số", width: 9 }, { key: "quote_time", label: "Thời gian niêm yết", width: 26 },
  ];

  async function exportXlsx() {
    if (!S.fx.length && !S.gold.length) return;
    const sortFx = S.fx.slice().sort((a, b) => a.date.localeCompare(b.date) || a.bank.localeCompare(b.bank) || a.ord - b.ord)
      .map((r) => ({ ...r, cash_sell: r.bank === "VCB" ? null : r.cash_sell }));
    const sheets = [{ name: "Ty_gia", columns: XL_FX_COLS, rows: sortFx }];
    for (const b of S.banks) {
      const rows = mainRows().filter((r) => r.bank === b);
      if (!rows.length) continue;
      const codes = [...new Set(rows.map((r) => r.code))].sort((x, y) => curRank(x) - curRank(y) || x.localeCompare(y));
      const byDate = new Map();
      rows.forEach((r) => { if (!byDate.has(r.date)) byDate.set(r.date, { date: r.date }); byDate.get(r.date)[r.code] = r.transfer_sell; });
      sheets.push({
        name: `Ban_ra_${b}`,
        columns: [{ key: "date", label: "Ngày", width: 12 }, ...codes.map((c) => ({ key: c, label: c, num: true, width: 12 }))],
        rows: [...byDate.values()].sort((x, y) => x.date.localeCompare(y.date)),
      });
    }
    if (S.gold.length) {
      sheets.push({
        name: "Gia_vang_EXIM",
        columns: [{ key: "date", label: "Ngày", width: 12 }, { key: "name", label: "Loại vàng", width: 60 },
          { key: "cash_buy", label: "Mua tiền mặt", num: true, width: 16 }, { key: "transfer_buy", label: "Mua chuyển khoản", num: true, width: 17 },
          { key: "transfer_sell", label: "Bán chuyển khoản", num: true, width: 17 }, { key: "cash_sell", label: "Bán tiền mặt", num: true, width: 16 },
          { key: "quote_no", label: "Bảng số", width: 9 }, { key: "quote_time", label: "Thời gian niêm yết", width: 26 }],
        rows: S.gold.slice().sort((a, b) => a.date.localeCompare(b.date) || a.ord - b.ord),
      });
    }
    const filename = `TyGia_${S.banks.join("-")}_${rangeTag()}.xlsx`;
    const btn = $("#xlsxBtn");
    btn.disabled = true;
    try {
      const res = await fetch("/api/export", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename, sheets }) });
      if (!res.ok) throw new Error(res.statusText);
      download(await res.blob(), filename);
      toast(`Đã xuất ${filename}`, "ok");
    } catch (e) {
      toast("Xuất Excel thất bại: " + e.message, "err");
    } finally { btn.disabled = false; }
  }

  function exportCsv() {
    let cols, rows, name;
    if (S.tab === "gold") {
      cols = [["date", "Ngày"], ["name", "Loại vàng"], ["cash_buy", "Mua TM"], ["transfer_buy", "Mua CK"], ["transfer_sell", "Bán CK"], ["cash_sell", "Bán TM"]];
      rows = S.gold.filter((r) => !S.goldF.date || r.date === S.goldF.date); name = "GiaVang";
    } else {
      cols = XL_FX_COLS.map((c) => [c.key, c.label]);
      rows = filteredFx(); name = "TyGia";
    }
    const q = (v) => { if (v == null) return ""; const s = String(v); return /[",\n;]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const csv = "\ufeff" + [cols.map((c) => q(c[1])).join(","), ...rows.map((r) => cols.map(([k]) => q(r[k])).join(","))].join("\n");
    const fn = `${name}_${rangeTag()}.csv`;
    download(new Blob([csv], { type: "text/csv;charset=utf-8" }), fn);
    toast(`Đã xuất ${nf0.format(rows.length)} dòng → ${fn}`, "ok");
  }

  function download(blob, name) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  // -------------------------------------------------------------- sidebar --
  const openSidebar = () => { $("#sidebar").classList.add("open"); $("#scrim").classList.add("show"); };
  const closeSidebar = () => { $("#sidebar").classList.remove("open"); $("#scrim").classList.remove("show"); };

  // --------------------------------------------------------------- events --
  form.addEventListener("submit", (e) => { e.preventDefault(); run(); });
  form.addEventListener("change", () => { updateEstimate(); persist(); });
  startEl.addEventListener("input", () => { if (S.mode === "range" && endEl.value && endEl.value < startEl.value) endEl.value = startEl.value; updateEstimate(); });
  endEl.addEventListener("input", updateEstimate);
  $("#stopBtn").addEventListener("click", stop);
  $("#modeSeg").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setMode(b.dataset.mode); });
  $("#quoteSeg").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { S.quote = b.dataset.quote; setSeg("#quoteSeg", "quote", S.quote); persist(); } });
  $("#presets").addEventListener("click", (e) => {
    const b = e.target.closest("[data-preset]"); if (!b) return;
    const r = presetRange(b.dataset.preset);
    startEl.value = r.s; endEl.value = r.e;
    setMode(r.mode);
  });
  function stepDay(n) {
    const d = addDays(parse(startEl.value || todayStr()), n);
    if (iso(d) > todayStr()) return toast("Không thể chọn ngày trong tương lai");
    startEl.value = iso(d);
    updateEstimate(); persist();
    if (!S.running) run();
  }
  $$(".day-step [data-step]").forEach((b) => b.addEventListener("click", () => stepDay(+b.dataset.step)));
  $("#quickToday").addEventListener("click", () => { startEl.value = todayStr(); setMode("single"); run(); });

  $("#themeBtn").addEventListener("click", toggleTheme);
  function toggleTheme() {
    const r = document.documentElement;
    r.dataset.theme = r.dataset.theme === "dark" ? "light" : "dark";
    persist();
    if (S.tab === "chart") renderChart();
    renderKpis();
  }
  $("#menuBtn").addEventListener("click", openSidebar);
  $("#scrim").addEventListener("click", closeSidebar);

  $("#tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { S.tab = b.dataset.tab; renderTab(); } });

  // table interactions
  $("#q").addEventListener("input", debounce((e) => { S.table.q = e.target.value; S.table.page = 1; renderTable(); }, 120));
  $("#fBank").addEventListener("change", (e) => { S.table.bank = e.target.value; S.table.page = 1; renderTable(); });
  $("#fDate").addEventListener("change", (e) => { S.table.date = e.target.value; S.table.page = 1; renderTable(); });
  $("#fMain").addEventListener("change", (e) => { S.table.main = e.target.checked; S.table.page = 1; renderTable(); });
  $("#curChips").addEventListener("click", (e) => {
    const b = e.target.closest("[data-cur]"); if (!b) return;
    const c = b.dataset.cur;
    if (c === "__clear") S.table.cur.clear();
    else S.table.cur.has(c) ? S.table.cur.delete(c) : S.table.cur.add(c);
    S.table.page = 1; renderTable();
  });
  $("#fxTable thead").addEventListener("click", (e) => {
    const th = e.target.closest("th.sortable"); if (!th) return;
    const k = th.dataset.k, s = S.table.sort;
    if (s.key === k) s.dir *= -1; else { s.key = k; s.dir = FX_COLS.find((c) => c.key === k)?.num || k === "date" ? -1 : 1; }
    renderTable();
  });
  $("#pager").addEventListener("click", (e) => { const b = e.target.closest("[data-p]"); if (b && !b.disabled) { S.table.page = +b.dataset.p; renderTable(); $(".table-wrap", $('[data-pane="table"]')).scrollTop = 0; } });

  // chart
  $("#cCur").addEventListener("change", (e) => { S.chart.cur = e.target.value; renderChart(); });
  $("#cMetric").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { S.chart.metric = b.dataset.m; renderChart(); } });
  addEventListener("resize", debounce(() => S.tab === "chart" && renderChart(), 150));

  // compare / pivot / gold / log
  $("#cmpDate").addEventListener("change", (e) => { S.cmp.date = e.target.value; renderCompare(); });
  $("#pBank").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b && !b.disabled) { S.pivot.bank = b.dataset.b; setSeg("#pBank", "b", b.dataset.b); renderPivot(); } });
  $("#pMetric").addEventListener("change", (e) => { S.pivot.metric = e.target.value; renderPivot(); });
  $("#pDelta").addEventListener("change", (e) => { S.pivot.delta = e.target.checked; renderPivot(); });
  $("#gDate").addEventListener("change", (e) => { S.goldF.date = e.target.value; renderGold(); });
  $("#logFilter").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { S.logF = b.dataset.f; renderLog(); } });
  $("#clearCache").addEventListener("click", async () => {
    const r = await fetch("/api/cache/clear", { method: "POST" }).then((x) => x.json()).catch(() => null);
    toast(r ? `Đã xoá ${r.removed} mục bộ nhớ đệm` : "Không xoá được bộ nhớ đệm", r ? "ok" : "err");
  });

  $("#xlsxBtn").addEventListener("click", exportXlsx);
  $("#csvBtn").addEventListener("click", exportCsv);

  // keyboard
  document.addEventListener("keydown", (e) => {
    const typing = /INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName) && document.activeElement.type !== "checkbox";
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); run(); return; }
    if (e.key === "Escape") { if (S.running) stop(); closeSidebar(); document.activeElement?.blur(); return; }
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "/") { e.preventDefault(); S.tab = "table"; renderTab(); $("#q").focus(); }
    else if (e.key === "e" || e.key === "E") exportXlsx();
    else if (e.key === "t" || e.key === "T") toggleTheme();
    else if (S.mode === "single" && e.key === "ArrowLeft") stepDay(-1);
    else if (S.mode === "single" && e.key === "ArrowRight") stepDay(1);
    else if (/^[1-6]$/.test(e.key)) { const b = $$("#tabs button")[+e.key - 1]; if (b && b.style.display !== "none") { S.tab = b.dataset.tab; renderTab(); } }
  });

  // ---------------------------------------------------------------- init --
  if (location.protocol === "file:") {
    $("#fileBanner").classList.remove("hidden");
    $("#runBtn").disabled = true;
  }
  applySaved();
  updateEstimate();
  renderAll();
})();
