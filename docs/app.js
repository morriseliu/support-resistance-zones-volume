/* 支撑压力区扫描 · 量能变体 - 纯静态只读站。快照信息每次都加时间戳取最新；扫描文件用快照发布时间做缓存键，同一份快照不再重新取，换快照才重新取。不写任何数据，不调用任何写接口。A 股与美股两个市场：美股只做完好支撑的放量 / 缩量分区，不做翻转（见 US_VOLUME_EXTENSION_20261213.md）。*/
"use strict";
const $ = (id) => document.getElementById(id);

let DATA = { A: [], US: [] };
let MANIFEST = null;
let curMarket = "A";
let curTab = "expansion";
let curDanger = "support";
let curSupKind = "all";
let selected = null;
let lastRowKey = null;
let US_LOAD_ERROR = "";

function findVisibleRow(key) {
  if (!key) return null;
  return $("listRows") ? $("listRows").querySelector('[data-key="' + key + '"]') : null;
}

function bust(url) {
  const sep = url.includes("?") ? "&" : "?";
  return url + sep + "t=" + Date.now();
}

function fmtPct(x) {
  if (x === null || x === undefined) return "—";
  return (x * 100).toFixed(2) + "%";
}

// 入选价标注（2026-12-14 用户要求）：只标 A 股支撑名单，每只都标。入选价 =
// 首次进入支撑危险区那天的收盘价（发布时算好存 entry_date/entry_close，离开
// 名单再回来按回来那天重算，从 2026-12-14 起记，不回填之前）；今日涨跌
// today_pct 也是发布时按 K 线最后两根算的。较入选价 = 当前收盘/入选价-1，
// 这里现算。两个涨跌都写；没有入选记录就不标。只展示事实，不打分、不给信号。
function fmtSignedPct(x) {
  if (x === null || x === undefined) return "—";
  return (x > 0 ? "+" : "") + (x * 100).toFixed(2) + "%";
}
function pctSpan(x) {
  const cls = x === null || x === undefined ? "" : x > 0 ? "pctUp" : x < 0 ? "pctDown" : "";
  return '<span class="' + cls + '">' + fmtSignedPct(x) + "</span>";
}
function entryMeta(r) {
  if (!r.entry_close || r.close === null || r.close === undefined) return "";
  const cum = r.close / r.entry_close - 1;
  const d = (r.entry_date || "").split("-");
  const dTxt = d.length === 3 ? Number(d[1]) + "月" + Number(d[2]) + "日" : (r.entry_date || "");
  return "入选价 <b>" + r.entry_close.toFixed(2) + "</b>（" + dTxt + "）· 较入选价 " + pctSpan(cum);
}
function todayLine(r) {
  if (r.today_pct === null || r.today_pct === undefined) return "";
  return '<div class="today">今日 ' + pctSpan(r.today_pct) + "</div>";
}


function fmtRatio(x) {
  if (x === null || x === undefined) return "—";
  return Number(x).toFixed(2);
}

function zoneText(z) {
  if (!z) return "";
  const dates = z.touches.map((t) => t.date).join(" / ");
  let s = z.lo.toFixed(2) + " – " + z.hi.toFixed(2) + " · " + z.n_touches + " 次 · " + dates;
  if (z.flipped) s += '<span class="tag flip">翻转</span>';
  if (z.flipped && z.hold_status === "invalid") s += '<span class="tag">未托住</span>';
  if (z.flipped && z.hold_status === "unverifiable") s += '<span class="tag">未验证</span>';
  if (z.crossed_edge) s += '<span class="tag">已穿区沿</span>';
  if (z.weekly_same_price) s += '<span class="tag wk">日周同价</span>';
  return '<div class="zone' + (z.flipped ? " flipZone" : "") + '">' + s + "</div>";
}

function tradingDaysBetween(fromDate, toDate) {
  // 仅按周一至周五计（不含节假日，属近似口径，见代码注释）；用于过期提示。
  let n = 0;
  const d = new Date(fromDate + "T00:00:00");
  const end = new Date(toDate + "T00:00:00");
  while (d < end) {
    d.setDate(d.getDate() + 1);
    const w = d.getDay();
    if (w !== 0 && w !== 6) n++;
  }
  return n;
}

function renderBanner() {
  const el = $("banner");
  if (!MANIFEST) {
    el.className = "banner stale";
    el.innerHTML = "<b>快照未发布。</b>暂无已核验的扫描快照数据。";
    return;
  }
  const m = MANIFEST;
  const today = new Date();
  const todayStr = today.getFullYear() + "-" + String(today.getMonth() + 1).padStart(2, "0") + "-" + String(today.getDate()).padStart(2, "0");
  const snapA = m.snapshot_date_a || "";
  const snapUS = m.snapshot_date_us || "";
  const oldest = [snapA, snapUS].filter(Boolean).sort()[0] || "";
  const age = oldest ? tradingDaysBetween(oldest, todayStr) : 999;
  const stale = age > 2;
  el.className = "banner" + (stale ? " stale" : "");
  const val = m.validation || {};
  const valText = val.status === "PASS"
    ? '<span class="ok">校验通过</span>'
    : '<span class="bad">校验：' + (val.status || "未知") + "</span>";
  const vr = m.volume_rule || {};
  el.innerHTML =
    "快照：A 股 <b>" + (snapA || "—") + "</b>" + (snapUS ? " · 美股 <b>" + snapUS + "</b>" : "") + " · " + valText +
    '<br><span class="dim">生成 ' + (m.generated_at || "—") + "（UTC）· 成功取数 A 股 " + (m.a_success ?? "—") + "/" + (m.a_universe ?? "—") +
    (snapUS ? " · 美股 " + (m.us_success ?? "—") + "/" + (m.us_universe ?? "—") : "") +
    (val.checked_at ? " · 校验 " + val.checked_at : "") + (val.details ? " · " + val.details : "") +
    "<br>量能规则：窗口 " + (vr.window ?? "—") + " 日 · 放量 R ≥ " + (vr.expansion_min ?? "—") + " · 缩量 R ≤ " + (vr.contraction_max ?? "—") + "（美股只做完好支撑）</span>" +
    (stale ? '<br><b class="bad">过期提示：快照已超过 2 个交易日未更新（最早快照日 ' + oldest + "，距今约 " + age + " 个交易日），请以最新快照发布为准，旧数据不得当作新数据使用。</b>" : "");
}

function allZones(r) {
  return (r.supports || []).concat(r.resistances || [], r.flipped_supports || [], r.flipped_resistances || []);
}

function tabFilter(tab, danger) {
  // 三个名单的取数口径，与发布时校验的口径一致（变体名单是支撑危险名单的子集）。
  if (danger === "resistance") return (tab === "original" || tab === "new") ? "in_resistance_danger" : null;
  if (tab === "expansion") return "in_expansion_list";
  if (tab === "contraction") return "in_contraction_list";
  return "in_support_danger";
}

// 支撑名单分两类（2026-11-30 用户要求）：完好支撑 = 名单里没有翻转区；
// 翻转支撑 = 名单里含有翻转区（同时有完好区的也归在翻转支撑里）。两类互不重叠，
// 只数相加等于当前名单总数。完好区按新规则计：跌破区下沿的完好区不算。
// 翻转区按托住验证规则计（2026-11-30 用户采纳）：未托住/未验证的翻转区不算。
// 危险距离口径 2026-12-12 起支撑侧由 3% 改为 1%（两仓库同改，见 NEAR_PCT_CHANGE_20261212.md）。
// 2026-12-12 晚更正（刘：只改支撑）：压力侧恢复 3%，支撑侧 2027-01-01 改为 2%。
function hasFlippedSupport(r) {
  return (r.flipped_supports || []).some((z) => z.distance <= 0.02 && z.hold_status !== "invalid" && z.hold_status !== "unverifiable");
}

function renderSummary() {
  const all = DATA[curMarket] || [];
  const ns = all.filter((r) => r.in_support_danger).length;
  const nr = all.filter((r) => r.in_resistance_danger).length;
  const ne = all.filter((r) => r.in_expansion_list).length;
  const nc = all.filter((r) => r.in_contraction_list).length;
  const nns = all.filter((r) => r.in_support_danger && r.is_new_danger).length;
  const nnr = all.filter((r) => r.in_resistance_danger && r.is_new_danger).length;
  const nne = all.filter((r) => r.in_expansion_list && r.is_new_danger).length;
  const nnc = all.filter((r) => r.in_contraction_list && r.is_new_danger).length;
  const tabName = curTab === "expansion" ? "放量变体" : curTab === "contraction" ? "缩量变体" : "原版危险区";
  const curCount = curTab === "expansion" ? ne : curTab === "contraction" ? nc : ns;
  const curNew = curTab === "expansion" ? nne : curTab === "contraction" ? nnc : nns;
  if (curMarket === "US") {
    // 美股名单只含完好支撑（发布时已过滤），翻转不进名单、不分细类。
    const nIntact = all.filter((r) => r.in_support_danger && !hasFlippedSupport(r)).length;
    $("tabSummary").innerHTML = "当前美股（只做完好支撑）：<b>" + tabName + "</b> <b>" + curCount + "</b> 只（新增 <b>" + curNew + "</b> 只） · 完好支撑危险区 <b>" + nIntact + "</b> 只 · 放量变体 <b>" + ne + "</b> 只 · 缩量变体 <b>" + nc + "</b> 只" + (US_LOAD_ERROR ? " · " + US_LOAD_ERROR : "");
    return;
  }
  $("tabSummary").innerHTML = "当前：" + tabName + "支撑危险区 <b>" + curCount + "</b> 只（新增 <b>" + curNew + "</b> 只） · 原版支撑危险区 <b>" + ns + "</b> 只（新增 <b>" + nns + "</b> 只） · 原版压力危险区 <b>" + nr + "</b> 只（新增 <b>" + nnr + "</b> 只）";
}

function renderList() {
  renderSummary();
  // 完好/翻转分类说明只针对 A 股；美股不分细类。
  $("kindNote").style.display = curMarket === "A" ? "block" : "none";
  const key = tabFilter(curTab, curDanger);
  if (!key) {
    $("supKindTabs").style.display = "none";
    $("listRows").innerHTML = '<div class="empty">本变体只过滤支撑名单，不另设压力名单。压力危险区请看「原版危险区」。</div>';
    return;
  }
  // 分类子选项只在 A 股支撑名单视图下显示；美股不分细类（名单已只含完好支撑）。
  $("supKindTabs").style.display = (curMarket === "A" && curDanger === "support") ? "flex" : "none";
  const distKey = curDanger === "support" ? "nearest_support_distance" : "nearest_resistance_distance";
  const marketLabel = curMarket === "A" ? "A 股" : "美股";
  const ccy = curMarket === "A" ? " 元" : " 美元";
  let rows = (DATA[curMarket] || []).filter((r) => r[key]);
  if (curTab === "new") rows = rows.filter((r) => r.is_new_danger);
  // 美股名单只含完好支撑：发布时已过滤，这里再拦一道，翻转绝不进美股视图。
  if (curMarket === "US") rows = rows.filter((r) => !hasFlippedSupport(r));
  if (curMarket === "A" && curDanger === "support") {
    const nFlip = rows.filter((r) => hasFlippedSupport(r)).length;
    const nIntact = rows.length - nFlip;
    document.querySelectorAll("#supKindTabs button").forEach((b) => {
      const k = b.getAttribute("data-kind");
      b.textContent = k === "all" ? "全部（" + rows.length + "）" : k === "intact" ? "完好支撑（" + nIntact + "）" : "翻转支撑（" + nFlip + "）";
      b.classList.toggle("on", k === curSupKind);
    });
    if (curSupKind === "intact") rows = rows.filter((r) => !hasFlippedSupport(r));
    if (curSupKind === "flipped") rows = rows.filter((r) => hasFlippedSupport(r));
  }
  rows.sort((a, b) => { const cum=(r)=>(r.entry_close&&r.close!=null)?r.close/r.entry_close-1:null; const ca=cum(a),cb=cum(b); if(ca!==null&&cb!==null)return cb-ca; if(ca!==null)return -1; if(cb!==null)return 1; return (a[distKey] ?? 9) - (b[distKey] ?? 9); });
  $("listRows").innerHTML = rows.map((r) => {
    const zones = curDanger === "support"
      ? (r.supports || []).concat(r.flipped_supports || [])
      : (r.resistances || []).concat(r.flipped_resistances || []);
    const nearPct = curDanger === "support" ? 0.02 : 0.03;
    const near = zones.filter((z) => z.distance <= nearPct).map(zoneText).join("");
    const showEntry = curMarket === "A" && curDanger === "support";
    const meta = [];
    if (showEntry && entryMeta(r)) meta.push(entryMeta(r));
    meta.push((curDanger === "support" ? "距支撑区 " : "距压力区 ") + "<b>" + fmtPct(r[distKey]) + "</b>");
    meta.push("R <b>" + fmtRatio(r.volume_ratio) + "</b>");
    return '<div class="card" data-key="' + curMarket + ":" + r.symbol + '">'
      + '<div class="cardTop"><div><span class="sym">' + r.symbol + '</span><span class="name">' + (r.name || "") + "</span>"
      + (r.is_new_danger ? '<span class="tag new">新增</span>' : "") + (curMarket === "A" && curDanger === "support" && r.mild_volume ? '<span class="tag exp">温和放量</span>' : "") + "</div>"
      + '<div class="price"><b>' + (r.close === null ? "数据未取到" : r.close.toFixed(2) + ccy) + "</b>"
      + (showEntry ? todayLine(r) : "") + "</div></div>"
      + '<div class="meta">' + meta.join(" · ") + "</div>"
      + (near ? '<div class="zones">' + near + "</div>" : "")
      + "</div>";
  }).join("") || '<div class="empty">暂无进入该名单的票。</div>';
  document.querySelectorAll("#listRows .card").forEach((el) => {
    el.addEventListener("click", () => showDetail(el.getAttribute("data-key")));
  });
}

function renderTab() {
  const isRemoved = curTab === "removed";
  $("removedSection").style.display = isRemoved ? "block" : "none";
  if (isRemoved) { $("historySection").style.display = "none"; $("tabSummary").style.display = "none"; $("dangerTabs").style.display = "none"; $("supKindTabs").style.display = "none"; $("liveTableWrap").style.display = "none"; $("liveNote").style.display = "none"; renderRemoved(); return; }
  const isHistory = curTab === "history";
  $("historySection").style.display = isHistory ? "block" : "none";
  $("tabSummary").style.display = isHistory ? "none" : "block";
  // 支撑 / 压力子视图只在 A 股实时名单下显示；美股只有支撑侧变体名单。
  $("dangerTabs").style.display = (!isHistory && curMarket === "A") ? "flex" : "none";
  $("supKindTabs").style.display = "none";
  $("liveTableWrap").style.display = isHistory ? "none" : "block";
  $("liveNote").style.display = isHistory ? "none" : "block";
  if (isHistory) loadHistory().catch(() => {});
  else renderList();
}

/* 历史回顾：每天收盘后发布的量能变体名单存档（2026-12-01 起；A 股每条带 flipped 完好/翻转分类，美股只存完好支撑）。
   数据文件 data/volume_lists.json（A 股）与 data/us_volume_lists.json（美股）由每晚归档任务从线上快照汇总生成，点进本视图时才取。*/
let HISTORY = { A: null, US: null };
let HIST_DATE = { A: null, US: null };
const _histNow = new Date();
let histYear = _histNow.getFullYear(), histMonth = _histNow.getMonth();
let histExpKind = "all", histConKind = "all";

function histDateStr(y, m, d) {
  return y + "-" + String(m + 1).padStart(2, "0") + "-" + String(d).padStart(2, "0");
}

async function loadHistory() {
  if (HISTORY[curMarket]) { syncHistCalendarMonth(); renderCalendar(); renderHistoryLists(); return; }
  const file = curMarket === "A" ? "data/volume_lists.json" : "data/us_volume_lists.json";
  const label = curMarket === "A" ? "历史名单" : "美股历史名单";
  $("calHint").textContent = "正在加载历史名单……";
  try {
    HISTORY[curMarket] = await fetchJSON(bust(file), label);
    try { await loadRemoved(curMarket === "US"); } catch (e) { /* 移走记录取不到不挡名单 */ }
  } catch (e) {
    $("calHint").textContent = label + "取不到：" + e.message + "，请稍后重试。";
    throw e;
  }
  const keys = Object.keys(HISTORY[curMarket].dates || {}).sort();
  if (keys.length && !HIST_DATE[curMarket]) {
    HIST_DATE[curMarket] = keys[keys.length - 1];
  }
  syncHistCalendarMonth();
  $("calHint").textContent = "";
  renderCalendar(); renderHistoryLists();
}

function syncHistCalendarMonth() {
  const ds = HIST_DATE[curMarket];
  if (!ds) return;
  const parts = ds.split("-").map(Number);
  histYear = parts[0]; histMonth = parts[1] - 1;
}

function renderCalendar() {
  const histData = HISTORY[curMarket];
  if (!histData) return;
  const histDate = HIST_DATE[curMarket];
  const dates = histData.dates || {};
  $("calMonth").textContent = histYear + "年" + (histMonth + 1) + "月";
  let html = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"].map((w) => '<div class="wd">' + w + "</div>").join("");
  const lead = (new Date(histYear, histMonth, 1).getDay() + 6) % 7;
  for (let i = 0; i < lead; i++) html += '<div class="calDay empty"></div>';
  const dim = new Date(histYear, histMonth + 1, 0).getDate();
  for (let d = 1; d <= dim; d++) {
    const ds = histDateStr(histYear, histMonth, d);
    const remHist = curMarket === "US" ? REMOVED_US : REMOVED;
    const has = !!dates[ds] || !!(remHist && remHist[ds]);
    const cls = "calDay" + (has ? " has" : " dim") + (ds === histDate ? " sel" : "");
    html += has
      ? '<button type="button" class="' + cls + '" data-date="' + ds + '">' + d + "</button>"
      : '<div class="' + cls + '">' + d + "</div>";
  }
  $("calGrid").innerHTML = html;
  $("calGrid").querySelectorAll("button.calDay").forEach((btn) => {
    btn.addEventListener("click", () => {
      HIST_DATE[curMarket] = btn.getAttribute("data-date");
      histExpKind = "all"; histConKind = "all";
      renderCalendar(); renderHistoryLists();
    });
  });
}

function historyRows(items, ccy) {
  return items.map((r) => '<tr><td><b>' + r.symbol + "</b>" + (r.flipped === true ? ' <span class="tag flip">翻转</span>' : "") + "<br>" + (r.name || "") + "</td><td>" + (r.close === null ? "数据未取到" : r.close.toFixed(2) + ccy) + "</td><td>" + fmtPct(r.nearest_support_distance) + "</td><td>" + fmtRatio(r.volume_ratio) + "</td></tr>").join("");
}

function histKindCounts(items) {
  const f = items.filter((r) => r.flipped === true).length;
  return { all: items.length, intact: items.length - f, flipped: f };
}
function histKindFilter(items, kind) {
  if (kind === "intact") return items.filter((r) => r.flipped !== true);
  if (kind === "flipped") return items.filter((r) => r.flipped === true);
  return items;
}
function renderHistKindTabs(elId, items, cur, onPick) {
  const counts = histKindCounts(items);
  const el = $(elId);
  el.style.display = "flex";
  el.querySelectorAll("button").forEach((b) => {
    const k = b.getAttribute("data-kind");
    b.textContent = k === "all" ? "全部（" + counts.all + "）" : k === "intact" ? "完好支撑（" + counts.intact + "）" : "翻转支撑（" + counts.flipped + "）";
    b.classList.toggle("on", k === cur);
    b.onclick = () => onPick(k);
  });
}

function renderHistoryLists() {
  const histData = HISTORY[curMarket];
  if (!histData) return;
  const histDate = HIST_DATE[curMarket];
  const entry = histDate ? histData.dates[histDate] : null;
  const marketLabel = curMarket === "A" ? "A 股" : "美股";
  const ccy = curMarket === "A" ? " 元" : " 美元";
  if (!entry) {
    $("historyMeta").textContent = "这天没有名单。";
    $("historyExpansionTitle").textContent = "";
    $("historyContractionTitle").textContent = "";
    $("histExpKindTabs").style.display = "none";
    $("histConKindTabs").style.display = "none";
    $("historyExpansionRows").innerHTML = "";
    $("historyContractionRows").innerHTML = "";
    $("historyNote").textContent = "";
    renderHistoryRemoved(histDate, curMarket === "US");
    return;
  }
  const parts = histDate.split("-").map(Number);
  $("historyMeta").innerHTML = "<b>" + parts[0] + "年" + parts[1] + "月" + parts[2] + "日</b>" + marketLabel + "名单（快照 " + entry.benchmark_date + "，校验 " + (entry.validation_status || "—") + "）· 放量变体 <b>" + entry.expansion.length + "</b> 只 · 缩量变体 <b>" + entry.contraction.length + "</b> 只";
  $("historyExpansionTitle").textContent = "放量变体（" + entry.expansion.length + " 只）";
  $("historyContractionTitle").textContent = "缩量变体（" + entry.contraction.length + " 只）";
  if (curMarket === "A") {
    renderHistKindTabs("histExpKindTabs", entry.expansion, histExpKind, (k) => { histExpKind = k; renderHistoryLists(); });
    renderHistKindTabs("histConKindTabs", entry.contraction, histConKind, (k) => { histConKind = k; renderHistoryLists(); });
    $("historyExpansionRows").innerHTML = historyRows(histKindFilter(entry.expansion, histExpKind), ccy);
    $("historyContractionRows").innerHTML = historyRows(histKindFilter(entry.contraction, histConKind), ccy);
  } else {
    // 美股历史只存完好支撑，不分细类。
    $("histExpKindTabs").style.display = "none";
    $("histConKindTabs").style.display = "none";
    $("historyExpansionRows").innerHTML = historyRows(entry.expansion, ccy);
    $("historyContractionRows").innerHTML = historyRows(entry.contraction, ccy);
  }
  const remHist2 = curMarket === "US" ? REMOVED_US : REMOVED;
  renderHistoryRemoved(remHist2 && remHist2[histDate] ? histDate : entry.benchmark_date, curMarket === "US");
  $("historyNote").textContent = "R = 当日成交量 / 前 20 日均量；放量 R ≥ 1.5，缩量 R ≤ 0.7。名单为当天收盘后发布的快照口径，只作回顾，不是买卖建议。" + (curMarket === "US" ? "美股名单只含完好支撑。" : "");
}

function drawChart(canvas, kl, rec) {
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  const padL = 56, padR = 10, padT = 14, padB = 22;
  const volH = 70, priceH = H - volH - padT - padB;
  const n = kl.date.length;
  let lo = Infinity, hi = -Infinity;
  for (let i = 0; i < n; i++) { lo = Math.min(lo, kl.low[i]); hi = Math.max(hi, kl.high[i]); }
  const zones = allZones(rec);
  zones.forEach((z) => { lo = Math.min(lo, z.lo); hi = Math.max(hi, z.hi); });
  const span = (hi - lo) || 1;
  lo -= span * 0.04; hi += span * 0.04;
  const px = (i) => padL + (i / Math.max(n - 1, 1)) * (W - padL - padR);
  const py = (v) => padT + ((hi - v) / (hi - lo)) * priceH;
  const cw = Math.max(1, (W - padL - padR) / n * 0.7);
  // 区色带：支撑蓝、压力/翻转橙、第二道及更远支撑灰虚线
  const supList = (rec.supports || []).slice();
  const resList = (rec.resistances || []).concat(rec.flipped_resistances || []);
  const flipSup = rec.flipped_supports || [];
  function band(z, color, fill, dashed, label) {
    ctx.fillStyle = fill;
    ctx.fillRect(padL, py(z.hi), W - padL - padR, py(z.lo) - py(z.hi));
    ctx.strokeStyle = color; ctx.lineWidth = 1.4;
    ctx.setLineDash(dashed ? [5, 4] : []);
    ctx.beginPath(); ctx.moveTo(padL, py(z.hi)); ctx.lineTo(W - padR, py(z.hi)); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(padL, py(z.lo)); ctx.lineTo(W - padR, py(z.lo)); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = color; ctx.font = "12px sans-serif"; ctx.textAlign = "left";
    ctx.fillText(label, padL + 4, Math.max(py(z.hi) - 4, 12));
  }
  supList.forEach((z, i) => {
    if (i === 0) band(z, "#2563eb", "rgba(37,99,235,0.12)", false,
      "支撑 " + z.lo.toFixed(2) + "–" + z.hi.toFixed(2) + " · " + z.n_touches + "次 · " + z.first_touch + "～" + z.last_touch);
    else band(z, "#6b7280", "rgba(107,114,128,0.08)", true,
      "支撑 " + z.lo.toFixed(2) + "–" + z.hi.toFixed(2) + " · " + z.n_touches + "次");
  });
  flipSup.forEach((z) => {
    if (z.hold_status === "invalid" || z.hold_status === "unverifiable") {
      band(z, "#6b7280", "rgba(107,114,128,0.08)", true,
        "翻转区（未托住） " + z.lo.toFixed(2) + "–" + z.hi.toFixed(2) + " · " + z.n_touches + "次");
    } else {
      band(z, "#d97706", "rgba(217,119,6,0.10)", false,
        "翻转支撑 " + z.lo.toFixed(2) + "–" + z.hi.toFixed(2) + " · " + z.n_touches + "次");
    }
  });
  resList.forEach((z) => band(z, "#d97706", "rgba(217,119,6,0.12)", false,
    (z.flipped ? "翻转压力 " : "压力 ") + z.lo.toFixed(2) + "–" + z.hi.toFixed(2) + " · " + z.n_touches + "次 · " + z.first_touch + "～" + z.last_touch));
  // K 线
  for (let i = 0; i < n; i++) {
    const up = kl.close[i] >= kl.open[i];
    const c = up ? "#e05252" : "#2ca06a";
    ctx.strokeStyle = c; ctx.fillStyle = c; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(px(i), py(kl.high[i])); ctx.lineTo(px(i), py(kl.low[i])); ctx.stroke();
    const y1 = py(Math.max(kl.open[i], kl.close[i])), y2 = py(Math.min(kl.open[i], kl.close[i]));
    ctx.fillRect(px(i) - cw / 2, y1, cw, Math.max(1, y2 - y1));
  }
  // 价格轴
  for (let k = 0; k <= 4; k++) {
    const v = lo + ((hi - lo) * k) / 4;
    ctx.fillStyle = "#4b5563"; ctx.font = "11px sans-serif"; ctx.textAlign = "left";
    ctx.strokeStyle = "#e5e7eb"; ctx.beginPath(); ctx.moveTo(padL, py(v)); ctx.lineTo(W - padR, py(v)); ctx.stroke();
  }
  // 成交量
  const vTop = padT + priceH + 8, vBot = H - padB;
  let vmax = 0; for (let i = 0; i < n; i++) vmax = Math.max(vmax, kl.volume[i] || 0);
  for (let i = 0; i < n; i++) {
    const up = kl.close[i] >= kl.open[i];
    ctx.fillStyle = up ? "#e05252" : "#2ca06a";
    const h = vmax ? ((kl.volume[i] || 0) / vmax) * (vBot - vTop) : 0;
    ctx.fillRect(px(i) - cw / 2, vBot - h, cw, h);
  }
  ctx.fillStyle = "#4b5563"; ctx.fillText("成交量", 4, vTop + 10);
  // 日期轴
  ctx.fillStyle = "#4b5563"; ctx.textAlign = "center";
  const step = Math.max(1, Math.floor(n / 6));
  for (let i = 0; i < n; i += step) ctx.fillText(kl.date[i].slice(0, 7), px(i), H - 6);
}

async function showDetail(key) {
  const [market, symbol] = key.split(":");
  const rec = (DATA[market] || []).find((r) => r.symbol === symbol);
  if (!rec) return;
  selected = rec;
  lastRowKey = key;
  const marketLabel = market === "A" ? "A 股" : "美股";
  const ccy = market === "A" ? " 元" : " 美元";
  const snapDate = MANIFEST ? (market === "A" ? MANIFEST.snapshot_date_a : MANIFEST.snapshot_date_us) : "—";
  $("detail").style.display = "block";
  $("detailTitle").textContent = rec.symbol + " " + (rec.name || "") + "（" + marketLabel + "）";
  $("detailMeta").innerHTML = "收盘价 " + (rec.close === null ? "数据未取到" : rec.close.toFixed(2) + ccy) + " · R 值 " + fmtRatio(rec.volume_ratio) + " · 快照日 " + (snapDate || "—")
    + (market === "A" && entryMeta(rec) ? " · " + entryMeta(rec) + " · 今日 " + pctSpan(rec.today_pct) : "");
  // 图在列表上方：先立刻把图滚到视野顶部，K 线画好后再滚一次（不平滑滚动，避免被拉到页面底部）。
  $("detail").scrollIntoView({ behavior: "auto", block: "start" });
  // 取 K 线失败时显示真实原因（HTTP 状态 / 网络错误），并重试一次；再失败就明说，不留空白图。
  let kl = null;
  let lastErr = null;
  for (let attempt = 0; attempt < 2 && !kl; attempt++) {
    try {
      // K 线文件名用 Yahoo 写法（BRK/B -> BRK-B），与发布文件名一致。
      const file = symbol.replace(/[.\\/^]/g, "-") + ".json";
      const url = bust("data/kline/" + market.toLowerCase() + "/" + file);
      const resp = await fetch(url);
      if (!resp.ok) throw new Error("HTTP " + resp.status + "（" + url.split("?")[0] + "）");
      kl = await resp.json();
    } catch (e) {
      lastErr = e;
      if (attempt === 0) await new Promise((r) => setTimeout(r, 600));
    }
  }
  if (!kl) {
    $("detailMeta").textContent += " · K 线数据未取到：" + (lastErr ? lastErr.message : "未知错误") + "。请把页面关掉重新打开再试一次。";
    return;
  }
  try {
    drawChart($("chart"), kl, rec);
  } catch (e) {
    $("detailMeta").textContent += " · 画图失败：" + e.message + "。";
    return;
  }
  $("detail").scrollIntoView({ behavior: "auto", block: "start" });
}

let DATA_VER = "";

// 取数失败时重试一次（手机网络抖动常见），并报出真实原因，不笼统说“检查网络”。
async function fetchJSON(url, label) {
  let lastErr = null;
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const resp = await fetch(url);
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      return await resp.json();
    } catch (e) {
      lastErr = e;
      if (attempt === 0) await new Promise((r) => setTimeout(r, 600));
    }
  }
  throw new Error(label + "取不到（" + (lastErr ? lastErr.message : "未知错误") + "）");
}

async function loadAll() {
  const m = await fetchJSON(bust("data/manifest.json"), "快照信息");
  MANIFEST = m;
  renderBanner();
  // 快照换了就先清空旧数据：没取到的市场宁可显示为空，也不能把旧快照的数据顶着新日期显示。
  const ver = m.generated_at ? encodeURIComponent(m.generated_at) : encodeURIComponent(m.snapshot_date_a || "");
  if (ver !== DATA_VER) { DATA = { A: [], US: [] }; DATA_VER = ver; US_LOAD_ERROR = ""; }
  // 只下危险区名单文件（约全量扫描的 1/4），两个市场并行取，页面先出名单；
  // 旧快照没有危险区文件时回退全量文件。
  const loadMarket = async (dangerFile, scanFile, label) => {
    try { return await fetchJSON("data/" + dangerFile + "?v=" + ver, label); }
    catch (e) { return await fetchJSON("data/" + scanFile + "?v=" + ver, label); }
  };
  const [aRes, usRes] = await Promise.allSettled([
    loadMarket("a_danger.json", "a_scan.json", "A 股数据"),
    loadMarket("us_danger.json", "us_scan.json", "美股数据"),
  ]);
  if (aRes.status === "fulfilled") DATA.A = aRes.value;
  // 美股数据随美股发布才有：没发布或取不到时只显示空名单并明说原因，
  // 绝不用 A 股数据或旧快照顶替。
  if (usRes.status === "fulfilled") { DATA.US = usRes.value; }
  else { DATA.US = []; US_LOAD_ERROR = "美股数据未发布或取不到（" + usRes.reason.message + "）。"; }
  renderBanner(); renderList();
  if (aRes.status === "rejected") throw aRes.reason;
}

document.querySelectorAll("#mainTabs button").forEach((b) => {
  b.addEventListener("click", () => {
    document.querySelectorAll("#mainTabs button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on"); curTab = b.getAttribute("data-tab");
    $("detail").style.display = "none"; selected = null; lastRowKey = null;
    renderTab();
  });
});
document.querySelectorAll("#marketTabs button").forEach((b) => {
  b.addEventListener("click", () => {
    document.querySelectorAll("#marketTabs button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on"); curMarket = b.getAttribute("data-market");
    // 美股没有压力视图：切过去时回到支撑视图，避免沿用 A 股的压力态。
    curDanger = "support";
    document.querySelectorAll("#dangerTabs button").forEach((x) => x.classList.toggle("on", x.getAttribute("data-danger") === "support"));
    $("detail").style.display = "none"; selected = null; lastRowKey = null;
    renderTab();
  });
});
$("calPrev").addEventListener("click", () => {
  histMonth--; if (histMonth < 0) { histMonth = 11; histYear--; }
  renderCalendar();
});
$("calNext").addEventListener("click", () => {
  histMonth++; if (histMonth > 11) { histMonth = 0; histYear++; }
  renderCalendar();
});
$("closeDetail").addEventListener("click", () => {
  $("detail").style.display = "none"; selected = null;
  // 回到刚才点的那一行（居中并短暂高亮），不留在页面最上面，不用重新往下滑。
  const tr = findVisibleRow(lastRowKey);
  if (tr) {
    tr.scrollIntoView({ behavior: "auto", block: "center" });
    tr.classList.add("returned");
    setTimeout(() => tr.classList.remove("returned"), 1600);
  }
});
document.querySelectorAll("#dangerTabs button").forEach((b) => {
  b.addEventListener("click", () => {
    document.querySelectorAll("#dangerTabs button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on"); curDanger = b.getAttribute("data-danger"); renderList();
  });
});
document.querySelectorAll("#supKindTabs button").forEach((b) => {
  b.addEventListener("click", () => {
    curSupKind = b.getAttribute("data-kind"); renderList();
  });
});
loadAll().catch((e) => { renderBanner(); if (e && e.message) $("loadError").textContent = "初次取数失败：" + e.message + "。请把页面关掉重新打开再试一次。"; });

/* 今日移走 / 历史移走 (2026-12-17): data/removed.json 由发布脚本按快照日
   累积，记录完好支撑名单里被移走的股票和原因。*/
let REMOVED = null, REMOVED_US = null;
async function loadRemoved(us) {
  if (us) { if (!REMOVED_US) REMOVED_US = await fetchJSON(bust("data/removed_us.json"), "美股移走名单"); return REMOVED_US; }
  if (!REMOVED) REMOVED = await fetchJSON(bust("data/removed.json"), "移走名单");
  return REMOVED;
}
function removedRows(items) {
  if (!items.length) return '<tr><td colspan="4">这天没有移走的。</td></tr>';
  return items.map((r) => '<tr><td><b>' + r.symbol + "</b><br>" + (r.name || "") + "</td><td>" +
    (r.prev_close == null ? "—" : r.prev_close.toFixed(2)) + " → " + (r.close == null ? "—" : r.close.toFixed(2)) +
    "</td><td>" + (r.pct == null ? "—" : pctSpan(r.pct)) + "</td><td>" + r.reason +
    (r.reason === "涨离支撑区" && r.distance != null ? "（距离 " + fmtPct(r.distance) + "）" : "") + "</td></tr>").join("");
}
async function renderRemoved() {
  try {
    const hist = await loadRemoved();
    const keys = Object.keys(hist).sort();
    const key = keys[keys.length - 1];
    if (!key) { $("removedMeta").textContent = "还没有移走记录。"; return; }
    const e = hist[key];
    $("removedMeta").innerHTML = "A股 <b>" + key + "</b> 从完好支撑名单移走 <b>" + e.removed.length + "</b> 只（跟 " + e.prev_date + " 名单比）";
    $("removedRows").innerHTML = removedRows(e.removed);
    try {
      const histUs = await loadRemoved(true);
      const keysUs = Object.keys(histUs).sort();
      const keyUs = keysUs[keysUs.length - 1];
      if (keyUs) {
        $("removedUsMeta").innerHTML = "美股 <b>" + keyUs + "</b> 从完好支撑名单移走 <b>" + histUs[keyUs].removed.length + "</b> 只（跟 " + histUs[keyUs].prev_date + " 名单比）";
        $("removedUsRows").innerHTML = removedRows(histUs[keyUs].removed);
      } else { $("removedUsMeta").textContent = "美股移走记录从今晚刷新起开始记。"; }
    } catch (err) { $("removedUsMeta").textContent = "美股移走记录从今晚刷新起开始记。"; }
  } catch (err) {
    $("removedMeta").textContent = "移走名单取不到：" + err.message;
  }
}
async function renderHistoryRemoved(snapshotDate, us) {
  const title = $("historyRemovedTitle"), body = $("historyRemovedRows");
  if (!title || !body) return;
  try {
    const hist = await loadRemoved(us);
    const e = snapshotDate ? hist[snapshotDate] : null;
    if (!e) { title.textContent = "这天移走（无记录）"; body.innerHTML = ""; return; }
    title.textContent = "这天从完好支撑移走（" + e.removed.length + " 只）";
    body.innerHTML = removedRows(e.removed);
  } catch (err) { title.textContent = ""; body.innerHTML = ""; }
}
