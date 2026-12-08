import ExcelJS from "exceljs";
import { NextResponse } from "next/server";
import { enrich, summarize, SCRIPT_NAMES, type ExportRow, type SummaryLine, type SectorCtx } from "../../lib/export-stats";

export const dynamic = "force-dynamic";
export const revalidate = 0;
export const runtime = "nodejs";
export const maxDuration = 60;

const BASE = ["trade_date", "script", "symbol", "kind", "bar_time", "entry", "stop_loss", "target1", "target2", "note"];
const OUTCOME = ["ref_price", "outcome_status", "first_hit", "hit_t2", "minutes_to_hit", "ret_15", "ret_30", "ret_60", "ret_eod", "mfe_pct", "mae_pct"];
const PEAK = ["peak_price", "peak_time", "minutes_to_peak"];
const PT_COLUMNS = "symbol,signal_type,score,grade,entry,stop_loss,target1,target2,setup,signal_time,metadata";

const todayIst = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
const shiftDays = (day: string, delta: number) => new Date(Date.parse(day + "T00:00:00Z") + delta * 86400000).toISOString().slice(0, 10);

async function fetchAll(base: string, key: string, table: string, params: Record<string, string>) {
  const rows: Record<string, unknown>[] = [];
  for (let offset = 0; offset < 50000; offset += 1000) {
    const url = new URL(`${base.replace(/\/$/, "")}/rest/v1/${table}`);
    for (const [k, v] of Object.entries(params)) url.searchParams.set(k, v);
    url.searchParams.set("limit", "1000");
    url.searchParams.set("offset", String(offset));
    const res = await fetch(url, { headers: { apikey: key, Authorization: "Bearer " + key }, cache: "no-store" });
    if (!res.ok) throw Object.assign(new Error(`${table} query failed`), { status: res.status });
    const page = (await res.json()) as Record<string, unknown>[];
    rows.push(...page);
    if (page.length < 1000) break;
  }
  return rows;
}

const SUMMARY_HEAD = ["Group", "Signals", "Measured", "T1 first", "SL first", "Same-candle (unknown)", "Neither", "Win rate % (T1 vs SL)",
  "Avg 30m %", "Avg 60m %", "Avg close %", "Avg best move %", "Avg worst move %", "% green at close", "Avg min to top", "Avg given back from top %"];
const DARK = { type: "pattern" as const, pattern: "solid" as const, fgColor: { argb: "FF1F2937" } };

function addSummary(sheet: ExcelJS.Worksheet, title: string, lines: SummaryLine[]) {
  sheet.addRow([title]).font = { bold: true, size: 12, color: { argb: "FF0B3D91" } };
  const head = sheet.addRow(SUMMARY_HEAD);
  head.font = { bold: true, color: { argb: "FFFFFFFF" } };
  head.eachCell(c => { c.fill = DARK; c.alignment = { wrapText: true, vertical: "middle" }; });
  for (const l of lines) {
    sheet.addRow([l.group, l.signals, l.measured, l.t1, l.sl, l.ambiguous, l.none, l.winRate, l.avg30, l.avg60, l.avgEod, l.avgMfe, l.avgMae, l.posEod, l.avgMinToPeak, l.avgGiveback]);
  }
  sheet.addRow([]);
}

export async function GET(request: Request) {
  const supabaseUrl = process.env.SUPABASE_URL;
  const key = process.env.SUPABASE_ANON_KEY;
  if (!supabaseUrl || !key) return NextResponse.json({ error: "Supabase server environment variables are not configured." }, { status: 500 });

  const q = new URL(request.url).searchParams;
  const today = todayIst();
  const daysParam = q.get("days") || "1";
  let from = q.get("date") || today;
  const to = q.get("date") || today;
  if (!q.get("date")) {
    const span = daysParam === "all" ? 120 : Math.min(Math.max(parseInt(daysParam, 10) || 1, 1), 120);
    from = shiftDays(today, -(span - 1));
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(to)) return NextResponse.json({ error: "Bad date." }, { status: 400 });

  const range = { and: `(trade_date.gte.${from},trade_date.lte.${to})`, order: "trade_date.asc,bar_time.asc" };
  // newest schema first; older databases (migrations not run yet) fall back to fewer columns
  let raw: Record<string, unknown>[] | null = null;
  let hasOutcomes = true;
  for (const columns of [[...BASE, ...OUTCOME, ...PEAK], [...BASE, ...OUTCOME], BASE]) {
    try {
      raw = await fetchAll(supabaseUrl, key, "pine_signals", { select: columns.join(","), ...range });
      hasOutcomes = columns.length > BASE.length;
      break;
    } catch { /* try the next, smaller column list */ }
  }
  if (!raw) return NextResponse.json({ error: "Pine signal query failed." }, { status: 502 });
  const sectors = new Map<string, SectorCtx>();
  try {
    const ctxRows = await fetchAll(supabaseUrl, key, "scanner_market_context", {
      select: "trade_date,symbol,sector_context", and: `(trade_date.gte.${from},trade_date.lte.${to})`,
    });
    for (const c of ctxRows as { trade_date: string; symbol: string; sector_context: SectorCtx | null }[]) sectors.set(`${c.trade_date}|${c.symbol}`, c.sector_context ?? {});
  } catch { /* sector columns stay empty */ }
  const rows = enrich(raw as unknown as ExportRow[], sectors);

  let pt: Record<string, unknown>[] = [];
  try {
    pt = await fetchAll(supabaseUrl, key, "scanner_signals", {
      select: PT_COLUMNS, signal_state: "eq.CONFIRMED", setup: "eq.STANDARD BREAK", "metadata->>timeframe": "in.(3,5)",
      and: `(signal_time.gte.${from}T00:00:00+05:30,signal_time.lt.${shiftDays(to, 1)}T00:00:00+05:30)`, order: "signal_time.asc",
    });
  } catch { /* PT sheet is optional */ }

  const wb = new ExcelJS.Workbook();
  wb.creator = "Prime Scanner";
  wb.created = new Date();

  // ---- Signals
  const ws = wb.addWorksheet("Signals", { views: [{ state: "frozen", ySplit: 1, xSplit: 3 }] });
  ws.columns = [
    { header: "Date", key: "trade_date", width: 11 }, { header: "Time (IST)", key: "time", width: 9 }, { header: "Symbol", key: "symbol", width: 14 },
    { header: "Script", key: "script", width: 16 }, { header: "Signal", key: "kind", width: 16 }, { header: "Side", key: "side", width: 7 },
    { header: "Stars", key: "stars", width: 7 }, { header: "W", key: "w", width: 5 }, { header: "Time bucket", key: "bucket", width: 12 },
    { header: "Brahmos same day", key: "brahmos", width: 11 }, { header: "Scripts agreeing (same side)", key: "confluence", width: 12 },
    { header: "Which scripts", key: "scripts_on_side", width: 34 }, { header: "Tier (A = Brahmos+MM+PX)", key: "tier", width: 10 },
    { header: "Sector", key: "sector", width: 22 }, { header: "Sector change %", key: "sector_change", width: 9 }, { header: "Sector gainer rank", key: "sector_gainer_rank", width: 8 },
    { header: "Sector loser rank", key: "sector_loser_rank", width: 8 }, { header: "Sector support", key: "sector_support", width: 26 }, { header: "Day top-10 gainer", key: "day_top10", width: 9 },
    { header: "Entry", key: "entry", width: 10 }, { header: "SL", key: "stop_loss", width: 10 }, { header: "T1", key: "target1", width: 10 }, { header: "T2", key: "target2", width: 10 },
    { header: "Risk %", key: "risk_pct", width: 8 }, { header: "First hit", key: "first_hit", width: 11 }, { header: "T2 reached", key: "hit_t2", width: 10 },
    { header: "Min to hit", key: "minutes_to_hit", width: 9 },
    { header: "After 15m %", key: "ret_15", width: 10 }, { header: "After 30m %", key: "ret_30", width: 10 }, { header: "After 60m %", key: "ret_60", width: 10 },
    { header: "At close %", key: "ret_eod", width: 10 }, { header: "Best move %", key: "mfe_pct", width: 10 }, { header: "Top price", key: "peak_price", width: 10 }, { header: "Top time", key: "peak_time", width: 9 }, { header: "Min to top", key: "minutes_to_peak", width: 9 }, { header: "Given back %", key: "giveback_pct", width: 10 }, { header: "Worst move %", key: "mae_pct", width: 10 },
    { header: "Outcome status", key: "outcome_status", width: 10 }, { header: "Note", key: "note", width: 60 },
  ];
  for (const r of rows) {
    ws.addRow({
      ...r, script: SCRIPT_NAMES[r.script] ?? r.script, w: r.w ? "W" : "", brahmos: r.brahmos_same_day ? "Yes" : "",
      hit_t2: r.hit_t2 == null ? "" : r.hit_t2 ? "Yes" : "No", day_top10: r.day_top10 ? "Yes" : "",
    });
  }
  const head = ws.getRow(1);
  head.font = { bold: true, color: { argb: "FFFFFFFF" } };
  head.height = 32;
  head.eachCell(c => { c.fill = DARK; c.alignment = { wrapText: true, vertical: "middle" }; });
  ws.autoFilter = { from: "A1", to: { row: 1, column: ws.columnCount } };
  const pctCols = ["ret_15", "ret_30", "ret_60", "ret_eod", "mfe_pct", "mae_pct"].map(k => ws.getColumn(k).number);
  ws.eachRow((row, n) => {
    if (n === 1) return;
    for (const c of pctCols) {
      const cell = row.getCell(c);
      if (typeof cell.value === "number") cell.font = { color: { argb: cell.value > 0 ? "FF15803D" : cell.value < 0 ? "FFB91C1C" : "FF6B7280" } };
    }
    const side = row.getCell("side").value;
    row.getCell("side").font = { bold: true, color: { argb: side === "BUY" ? "FF15803D" : "FFB91C1C" } };
  });

  // ---- Summary
  const sm = wb.addWorksheet("Summary");
  sm.columns = SUMMARY_HEAD.map((_, i) => ({ width: i === 0 ? 40 : 12 }));
  sm.addRow([`Pine-port signals ${from === to ? from : `${from} to ${to}`} · ${rows.length} signals`]).font = { bold: true, size: 14 };
  sm.addRow([hasOutcomes
    ? "Win rate = which level was touched first, T1 or SL (5m candles; a candle touching both is counted separately). Returns are in the signal's favour (SELL gains when price falls). Rows still OPEN are not final until the 15:10 candle."
    : "Outcome columns are missing in Supabase: run supabase/migrations/20261209_pine_outcomes.sql, then restart the app. Counts below work; results will be empty."]).font = { italic: true, color: { argb: "FF6B7280" } };
  sm.addRow([]);
  const labelled = rows.filter(r => r.side);
  addSummary(sm, "By signal type", summarize(labelled, r => `${SCRIPT_NAMES[r.script] ?? r.script} · ${r.kind}`));
  addSummary(sm, "By script", summarize(labelled, r => SCRIPT_NAMES[r.script] ?? r.script));
  addSummary(sm, "By time of day", summarize(labelled, r => r.bucket));
  addSummary(sm, "By side", summarize(labelled, r => r.side));
  addSummary(sm, "By stars (PX / Morning)", summarize(labelled.filter(r => r.stars != null), r => `${r.stars} star`));
  addSummary(sm, "With W vs without (PX / Morning)", summarize(labelled.filter(r => r.script === "PXS1" || r.script === "MORNING"), r => (r.w ? "W" : "no W")));
  addSummary(sm, "Brahmos stock the same day?", summarize(labelled, r => (r.brahmos_same_day ? "Brahmos stock" : "Not a Brahmos stock")));
  addSummary(sm, "Scripts agreeing on the same stock + side", summarize(labelled, r => `${r.confluence} script${r.confluence > 1 ? "s" : ""}`));
  addSummary(sm, "Tier (A = Brahmos + MM + PX only, B = Brahmos + a Prime script)", summarize(labelled, r => (r.tier ? `Tier ${r.tier}` : "Other")));
  addSummary(sm, "Sector support (sector in today's top 5 for the side)", summarize(labelled, r => r.sector_support));
  addSummary(sm, "Did it end among the day's top-10 BUY gainers? (BUY only)", summarize(labelled.filter(r => r.side === "BUY"), r => `${r.script === "BRAHMOS" ? "Brahmos" : SCRIPT_NAMES[r.script] ?? r.script} · ${r.day_top10 ? "top-10 gainer" : "not top-10"}`));
  addSummary(sm, "Signal + time of day", summarize(labelled, r => `${r.kind} · ${r.bucket}`));

  // ---- PT 5m signals (optional)
  if (pt.length) {
    const ps = wb.addWorksheet("PT 5m signals", { views: [{ state: "frozen", ySplit: 1 }] });
    ps.columns = ["Date", "Time (IST)", "Symbol", "Side", "Score", "Grade", "Entry", "SL", "T1", "T2", "First hit (60m)", "After 15m %", "After 30m %", "After 60m %"]
      .map(h => ({ header: h, width: h === "Symbol" ? 14 : 11 }));
    for (const s of pt) {
      // candle time from the engine result; signal_time is only when the worker observed it
      const candle = (s.metadata as { full_result?: { timestamp?: string } } | null)?.full_result?.timestamp;
      const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(new Date(String(candle || s.signal_time)));
      const g = (t: string) => parts.find(p => p.type === t)?.value ?? "";
      const oc = (s.metadata as { outcome?: { first_hit?: string | null; returns_pct?: Record<string, number> } } | null)?.outcome;
      ps.addRow([`${g("year")}-${g("month")}-${g("day")}`, `${g("hour") === "24" ? "00" : g("hour")}:${g("minute")}`, s.symbol, s.signal_type, s.score, s.grade, s.entry, s.stop_loss, s.target1, s.target2,
        oc?.first_hit ?? "", oc?.returns_pct?.["15"] ?? "", oc?.returns_pct?.["30"] ?? "", oc?.returns_pct?.["60"] ?? ""]);
    }
    const h = ps.getRow(1);
    h.font = { bold: true, color: { argb: "FFFFFFFF" } };
    h.eachCell(c => { c.fill = DARK; });
    ps.autoFilter = { from: "A1", to: { row: 1, column: ps.columnCount } };
  }

  const buffer = await wb.xlsx.writeBuffer();
  const name = `scanner-signals-${from === to ? from : `${from}_to_${to}`}.xlsx`;
  return new NextResponse(buffer as ArrayBuffer, {
    headers: {
      "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      "Content-Disposition": `attachment; filename="${name}"`,
      "Cache-Control": "no-store, max-age=0",
    },
  });
}
