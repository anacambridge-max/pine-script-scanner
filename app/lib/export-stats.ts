// Turns stored Pine signals into analysis-ready rows and summary tables for the Excel export.

export type ExportRow = {
  trade_date: string; script: string; symbol: string; kind: string; bar_time: string;
  entry: number | null; stop_loss: number | null; target1: number | null; target2: number | null; note: string | null;
  ref_price?: number | null; outcome_status?: string | null; first_hit?: string | null; hit_t2?: boolean | null;
  minutes_to_hit?: number | null; ret_15?: number | null; ret_30?: number | null; ret_60?: number | null;
  ret_eod?: number | null; mfe_pct?: number | null; mae_pct?: number | null;
  peak_price?: number | null; peak_time?: string | null; minutes_to_peak?: number | null;
};

export type Enriched = ExportRow & {
  time: string; side: "BUY" | "SELL" | ""; stars: number | null; w: boolean; bucket: string;
  risk_pct: number | null; giveback_pct: number | null; brahmos_same_day: boolean; confluence: number; scripts_on_side: string;
};

export const SCRIPT_NAMES: Record<string, string> = {
  PXS1: "PX Prime / S1", MORNING: "Morning Movers", BRAHMOS: "Brahmos V9", RT: "Rest Then Run",
};

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : v == null || v === "" ? null : Number.isFinite(Number(v)) ? Number(v) : null);

export function istParts(iso: string) {
  const parts = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(new Date(iso));
  const h = Number(parts.find(p => p.type === "hour")?.value ?? 0) % 24;
  const m = Number(parts.find(p => p.type === "minute")?.value ?? 0);
  return { h, m, text: `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}` };
}

export function timeBucket(minutes: number) {
  if (minutes < 9 * 60 + 30) return "09:15-09:30";
  if (minutes < 9 * 60 + 45) return "09:30-09:45";
  if (minutes < 10 * 60 + 15) return "09:45-10:15";
  if (minutes < 11 * 60 + 30) return "10:15-11:30";
  if (minutes < 13 * 60 + 30) return "11:30-13:30";
  return "13:30-15:10";
}

export function sideOf(kind: string): "BUY" | "SELL" | "" {
  const k = (kind || "").toUpperCase();
  return k.endsWith("SELL") ? "SELL" : k.endsWith("BUY") ? "BUY" : "";
}

/** Note starts with "3* W | ..." for PX/Morning rows (stars of the S1 master candle, W = yesterday closed near its high). */
export function parseHead(note: string | null) {
  const m = (note || "").match(/^(?:(\d)\*)?\s*(W)?\s*(?:\||$)/);
  return { stars: m && m[1] ? Number(m[1]) : null, w: !!(m && m[2]) };
}

export function enrich(rows: ExportRow[]): Enriched[] {
  const brahmosDays = new Set(rows.filter(r => r.script === "BRAHMOS").map(r => `${r.trade_date}|${r.symbol}`));
  const groups = new Map<string, Set<string>>();
  for (const r of rows) {
    const side = sideOf(r.kind);
    if (!side) continue;
    const key = `${r.trade_date}|${r.symbol}|${side}`;
    (groups.get(key) ?? groups.set(key, new Set()).get(key)!).add(r.script);
  }
  return rows.map(r => {
    const side = sideOf(r.kind);
    const t = istParts(r.bar_time);
    const entry = num(r.entry), stop = num(r.stop_loss);
    const scripts = groups.get(`${r.trade_date}|${r.symbol}|${side}`) ?? new Set<string>();
    const head = parseHead(r.note);
    return {
      ...r,
      entry, stop_loss: stop, target1: num(r.target1), target2: num(r.target2),
      ref_price: num(r.ref_price), ret_15: num(r.ret_15), ret_30: num(r.ret_30), ret_60: num(r.ret_60), ret_eod: num(r.ret_eod),
      mfe_pct: num(r.mfe_pct), mae_pct: num(r.mae_pct), minutes_to_hit: num(r.minutes_to_hit),
      peak_price: num(r.peak_price), minutes_to_peak: num(r.minutes_to_peak),
      giveback_pct: num(r.mfe_pct) != null && num(r.ret_eod) != null ? Math.round((num(r.mfe_pct)! - num(r.ret_eod)!) * 1000) / 1000 : null,
      time: t.text, side, stars: head.stars, w: head.w, bucket: timeBucket(t.h * 60 + t.m),
      risk_pct: entry && stop ? Math.round(Math.abs(entry - stop) / entry * 10000) / 100 : null,
      brahmos_same_day: brahmosDays.has(`${r.trade_date}|${r.symbol}`),
      confluence: scripts.size,
      scripts_on_side: [...scripts].sort().map(s => SCRIPT_NAMES[s] ?? s).join(" + "),
    };
  });
}

export type SummaryLine = {
  group: string; signals: number; measured: number; t1: number; sl: number; ambiguous: number; none: number;
  winRate: number | null; avg30: number | null; avg60: number | null; avgEod: number | null; avgMfe: number | null; avgMae: number | null; posEod: number | null; avgMinToPeak: number | null; avgGiveback: number | null;
};

const mean = (xs: number[]) => (xs.length ? Math.round(xs.reduce((a, b) => a + b, 0) / xs.length * 1000) / 1000 : null);
const vals = (rows: Enriched[], k: keyof Enriched) => rows.map(r => r[k]).filter((x): x is number => typeof x === "number");

/** Win rate = first level touched was T1, among signals where either T1 or SL was touched (ambiguous candles left out). */
export function summarize(rows: Enriched[], keyOf: (r: Enriched) => string): SummaryLine[] {
  const groups = new Map<string, Enriched[]>();
  for (const r of rows) (groups.get(keyOf(r)) ?? groups.set(keyOf(r), []).get(keyOf(r))!).push(r);
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([group, rs]) => {
    const t1 = rs.filter(r => r.first_hit === "T1").length;
    const sl = rs.filter(r => r.first_hit === "SL").length;
    const eod = vals(rs, "ret_eod");
    return {
      group, signals: rs.length, measured: rs.filter(r => r.ret_eod != null).length, t1, sl,
      ambiguous: rs.filter(r => r.first_hit === "AMBIGUOUS").length, none: rs.filter(r => r.first_hit === "NONE").length,
      winRate: t1 + sl ? Math.round(t1 / (t1 + sl) * 1000) / 10 : null,
      avg30: mean(vals(rs, "ret_30")), avg60: mean(vals(rs, "ret_60")), avgEod: mean(eod),
      avgMfe: mean(vals(rs, "mfe_pct")), avgMae: mean(vals(rs, "mae_pct")),
      avgMinToPeak: mean(vals(rs, "minutes_to_peak")), avgGiveback: mean(vals(rs, "giveback_pct")),
      posEod: eod.length ? Math.round(eod.filter(x => x > 0).length / eod.length * 1000) / 10 : null,
    };
  });
}
