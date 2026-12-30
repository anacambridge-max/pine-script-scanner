// Brahmos x Prime confluence, computed from today's pine_signals rows and confirmed PT signals.
//
// A stock has CONFLUENCE when a Brahmos V9 BUY (until 09:45) and at least one signal from the
// Prime family (Prime Technical, PRIME x S1 incl. TOP PICK, Morning Movers) exist the same day.

export type PineRow = {
  id: number; script: "PXS1" | "MORNING" | "BRAHMOS" | "RT" | "SIS"; symbol: string; kind: string; bar_time: string;
  price: number | null; entry: number | null; stop_loss: number | null; target1: number | null;
  target2: number | null; note: string | null;
  first_hit?: string | null;   // T1 | SL | AMBIGUOUS | NONE, measured by the worker
};
export type PtSignal = { symbol: string; signal_type: string; signal_state: string | null };

export type SymbolConfluence = {
  symbol: string;
  brahmos: PineRow | null;
  stars: number;
  prime: string[];     // e.g. ["TOP PICK", "PX PRIME", "PT"]
  rtMove: boolean;
  brahmosWatch: PineRow | null;   // Brahmos V9 setup (watch list) for today
  rtWatch: PineRow | null;
  tier: "A" | "B" | "C" | "";   // A = Brahmos + Prime, B = Brahmos only (or RT move + Prime), C = other
  label: string;       // "BRAHMOS + TOP PICK + PT"
};

const norm = (s: string) => String(s || "").trim().toUpperCase();

export function primeTag(row: PineRow): string | null {
  const kind = row.kind.toUpperCase();
  if (!kind.includes("BUY")) return null;           // Brahmos is BUY-only
  if (row.script === "PXS1") {
    if (kind.startsWith("TOP PICK")) return "TOP PICK";
    if (kind.startsWith("PRIME")) return "PX PRIME";
    if (kind.startsWith("S1")) return "PX S1";
  }
  if (row.script === "MORNING") {
    if (kind.startsWith("BOTH")) return "MM BOTH";
    if (kind.startsWith("PRIME")) return "MM PRIME";
    if (kind.startsWith("S1")) return "MM S1";
  }
  return null;
}

export const starCount = (note: string | null | undefined) => (String(note ?? "").match(/★/g) ?? []).length;

export function buildConfluence(rows: PineRow[], signals: PtSignal[] = []): Map<string, SymbolConfluence> {
  const map = new Map<string, SymbolConfluence>();
  const get = (symbol: string) => {
    const key = norm(symbol);
    let item = map.get(key);
    if (!item) {
      item = { symbol: key, brahmos: null, brahmosWatch: null, rtWatch: null, stars: 0, prime: [], rtMove: false, tier: "", label: "" };
      map.set(key, item);
    }
    return item;
  };
  const addPrime = (item: SymbolConfluence, tag: string) => { if (!item.prime.includes(tag)) item.prime.push(tag); };

  for (const row of rows) {
    const item = get(row.symbol);
    if (row.kind.toUpperCase() === "WATCH") {
      if (row.script === "BRAHMOS") item.brahmosWatch = row;
      else if (row.script === "RT") item.rtWatch = row;
    } else if (row.script === "BRAHMOS" && row.kind.toUpperCase().includes("BUY")) {
      // keep the earliest Brahmos signal of the day
      if (!item.brahmos || Date.parse(row.bar_time) < Date.parse(item.brahmos.bar_time)) {
        item.brahmos = row;
        item.stars = starCount(row.note);
      }
    } else if (row.script === "RT" && row.kind.toUpperCase().includes("MOVE")) {
      item.rtMove = true;
    } else {
      const tag = primeTag(row);
      if (tag) addPrime(item, tag);
    }
  }
  for (const s of signals) {
    if (s.signal_state === "CONFIRMED" && s.signal_type === "BUY") addPrime(get(s.symbol), "PT");
  }
  for (const item of map.values()) {
    if (item.brahmos && item.prime.length) item.tier = "A";
    else if (item.brahmos) item.tier = "B";
    else if (item.rtMove && item.prime.length) item.tier = "B";
    else if (item.rtMove) item.tier = "C";
    const parts = [item.brahmos ? "BRAHMOS" : "", ...item.prime, item.rtMove ? "RT MOVE" : ""].filter(Boolean);
    item.label = parts.join(" + ");
  }
  return map;
}

export type ConfluenceInfo = Pick<SymbolConfluence, "tier" | "label" | "stars">;

// Puts Brahmos-driven candidates first: tier A (Brahmos + Prime), then Brahmos alone, then the
// existing ranking untouched. Brahmos stocks missing from `base` are added from their own row.
export function rankWithBrahmos<T extends { signal: { symbol: string } }>(
  base: T[], confluence: Map<string, SymbolConfluence>, makeFromBrahmos: (row: PineRow) => T,
): T[] {
  const bySymbol = new Map(base.map(item => [norm(item.signal.symbol), item]));
  const brahmos = [...confluence.values()].filter(c => c.brahmos);
  const order = (a: SymbolConfluence, b: SymbolConfluence) =>
    (a.tier === "A" ? 0 : 1) - (b.tier === "A" ? 0 : 1)
    || b.stars - a.stars
    || Date.parse(a.brahmos!.bar_time) - Date.parse(b.brahmos!.bar_time);
  const front: T[] = [];
  for (const c of brahmos.sort(order)) {
    const existing = bySymbol.get(c.symbol);
    front.push(existing ?? makeFromBrahmos(c.brahmos!));
    bySymbol.delete(c.symbol);
  }
  const used = new Set(front.map(item => norm(item.signal.symbol)));
  return [...front, ...base.filter(item => !used.has(norm(item.signal.symbol)))];
}

// A stock is on the Brahmos V9 list only when a Brahmos V9 signal fired for it today (setups are not shown).
export const onBrahmosList = (c: SymbolConfluence | undefined) => !!c && !!c.brahmos;

// ---- TradingView-style merged labels ------------------------------------------------------
// One card per symbol + side + candle, listing every module that fired on that candle,
// in the same order and wording as the Pine "Prime Scanner" label: PT, PX PRIME, PX S1/TOP PICK, MM PRIME, MM S1/BOTH.

export type PtFull = {
  symbol: string; signal_type: string; signal_state: string | null; score: number | null; grade: string | null;
  signal_time: string | null; entry: number | null; stop_loss: number | null; target1: number | null; target2: number | null;
  metadata?: { full_result?: { timestamp?: string } };
};

export type MergedSignal = {
  key: string; symbol: string; side: "BUY" | "SELL"; time: string;
  lines: string[];          // e.g. ["PT BUY 86 PRIME A", "PX PRIME", "PX TOP PICK 3* W", "MM BOTH 3* W"]
  star: boolean;            // TOP PICK or BOTH on this candle -> orange
  entry: number | null; stop_loss: number | null; target1: number | null; target2: number | null;
};

const stripHead = (note: string | null) => {
  const m = String(note ?? "").match(/^(\d\*)?\s*(W)?/);
  return [m?.[1] ?? "", m?.[2] ?? ""].filter(Boolean).join(" ");
};

export function mergeTvSignals(rows: PineRow[], pt: PtFull[] = []): MergedSignal[] {
  const groups = new Map<string, MergedSignal & { order: Map<number, string>; rank: number }>();
  const slot = (symbol: string, side: "BUY" | "SELL", time: string) => {
    const t = Date.parse(time);
    const key = `${norm(symbol)}|${side}|${t}`;
    let g = groups.get(key);
    if (!g) {
      g = { key, symbol: norm(symbol), side, time, lines: [], star: false, entry: null, stop_loss: null, target1: null, target2: null, order: new Map(), rank: 9 };
      groups.set(key, g);
    }
    return g;
  };
  const take = (g: ReturnType<typeof slot>, rank: number, e: {entry: number | null; stop_loss: number | null; target1: number | null; target2: number | null}) => {
    if (rank < g.rank && e.entry != null) { g.rank = rank; g.entry = e.entry; g.stop_loss = e.stop_loss; g.target1 = e.target1; g.target2 = e.target2; }
  };
  for (const s of pt) {
    if (s.signal_state !== "CONFIRMED" || !["BUY", "SELL"].includes(s.signal_type)) continue;
    const g = slot(s.symbol, s.signal_type as "BUY" | "SELL", s.metadata?.full_result?.timestamp ?? s.signal_time ?? "");
    g.order.set(0, `PT ${s.signal_type} ${s.score == null ? "" : Math.round(s.score) + " "}${s.grade ?? ""}`.trim());
    take(g, 3, s);
  }
  for (const row of rows) {
    if (row.script !== "PXS1" && row.script !== "MORNING") continue;
    const kind = row.kind.toUpperCase();
    const side = kind.includes("SELL") ? "SELL" : kind.includes("BUY") ? "BUY" : null;
    if (!side) continue;
    const g = slot(row.symbol, side, row.bar_time);
    const head = stripHead(row.note);
    const px = row.script === "PXS1";
    if (kind.startsWith("PRIME")) g.order.set(px ? 1 : 3, px ? "PX PRIME" : "MM PRIME");
    else if (kind.startsWith("TOP PICK")) { g.order.set(2, `PX TOP PICK ${head}`.trim()); g.star = true; take(g, 0, row); }
    else if (kind.startsWith("S1")) { g.order.set(px ? 2 : 4, `${px ? "PX" : "MM"} S1 ${head}`.trim()); take(g, 1, row); }
    else if (kind.startsWith("BOTH")) { g.order.set(4, `MM BOTH ${head}`.trim()); g.star = true; take(g, 0, row); }
    if (kind.startsWith("PRIME")) take(g, 2, row);
  }
  return [...groups.values()].map(g => ({
    key: g.key, symbol: g.symbol, side: g.side, time: g.time,
    lines: [...g.order.entries()].sort((a, b) => a[0] - b[0]).map(x => x[1]),
    star: g.star, entry: g.entry, stop_loss: g.stop_loss, target1: g.target1, target2: g.target2,
  })).filter(g => g.lines.length);
}

export type AListItem = {
  key: string; symbol: string; side: "BUY" | "SELL"; time: string; qualifiedAt: string; scripts: string[]; count: number;
  hasPrime: boolean; hasBrahmos: boolean; reasons: string[];
  entry: number | null; stop_loss: number | null; target1: number | null; kinds: string[];
  tier: "A" | "B"; riskPct: number | null; noiseSl: boolean; sector: string | null; sectorFull: boolean;
  late: boolean; weakSide: boolean; topPick: boolean;
};

/** Stops tighter than this are inside normal 5m candle noise. */
export const NOISE_SL_PCT = 0.5;
export const SECTOR_CAP = 2;
/** IST minutes of the day: after LATE_FROM a new A-LIST stock is dimmed, from HIDE_FROM it is not shown at all. */
export const LATE_FROM = 9 * 60 + 45;
export const HIDE_FROM = 12 * 60;

const SCRIPT_SHORT: Record<PineRow["script"], string> = { PXS1: "PX", MORNING: "MM", BRAHMOS: "BRAHMOS", RT: "RT", SIS: "SIS" };

function istMinutes(iso: string): number {
  return Math.floor((((Date.parse(iso) + 330 * 60000) % 86400000) + 86400000) % 86400000 / 60000);
}

/** Why a group of signals qualifies (empty = does not). Rules come from the 30-session backtest (Oct 26 - Dec 7). */
function aListReasons(list: PineRow[], side: "BUY" | "SELL"): { reasons: string[]; strong: boolean } {
  const scripts = new Set(list.map(r => r.script));
  const kinds = list.map(r => r.kind.toUpperCase());
  const reasons: string[] = [];
  const topPick = kinds.some(k => k.includes("TOP PICK") || k.startsWith("BOTH"));
  if (scripts.size >= 3) reasons.push(`${scripts.size} SCRIPTS AGREE`);
  if (topPick) reasons.push("TOP PICK / BOTH");
  const strong = reasons.length > 0;
  if (!strong && scripts.has("MORNING") && scripts.has("PXS1")) reasons.push("MM + PX");
  // SELL had no edge in the backtest except PX TOP PICK SELL: other SELLs are only listed when 3+ scripts agree.
  if (side === "SELL" && !kinds.some(k => k.includes("TOP PICK")) && scripts.size < 3) return { reasons: [], strong: false };
  return { reasons, strong };
}

/**
 * A-LIST: the short list to actually look at. One row per stock and side. 30-session backtest (218 F&O stocks):
 *  - A = 3+ scripts agree, or a PX TOP PICK / Morning BOTH signal (stock-level close +0.4 to +0.7%).
 *  - B = Morning Movers + PX agree (close +0.46%).
 *  - a single script, or Brahmos/RT without Morning or PX, never makes the list (no edge on its own).
 *  - the time the stock qualified decides: after 09:45 it is dimmed (LATE), from 12:00 it is hidden.
 *  - SELL only with a TOP PICK or 3+ scripts, and dimmed otherwise.
 */
export function buildAList(rows: PineRow[], sectorOf: (symbol: string) => string | null = () => null): AListItem[] {
  const groups = new Map<string, PineRow[]>();
  for (const row of rows) {
    const kind = (row.kind || "").toUpperCase();
    const side = kind.endsWith("SELL") ? "SELL" : kind.endsWith("BUY") ? "BUY" : null;
    if (!side) continue;
    const key = `${String(row.symbol || "").trim().toUpperCase()}|${side}`;
    (groups.get(key) ?? groups.set(key, []).get(key)!).push(row);
  }
  const items: AListItem[] = [];
  for (const [key, list] of groups) {
    const [symbol, side] = key.split("|") as [string, "BUY" | "SELL"];
    const ordered = [...list].sort((a, b) => Date.parse(a.bar_time) - Date.parse(b.bar_time));
    // The first moment the group qualifies = when it would have appeared on the dashboard.
    let qualifiedAt: string | null = null;
    for (let i = 1; i <= ordered.length; i++) {
      if (aListReasons(ordered.slice(0, i), side).reasons.length) { qualifiedAt = ordered[i - 1].bar_time; break; }
    }
    if (!qualifiedAt || istMinutes(qualifiedAt) >= HIDE_FROM) continue;
    const { reasons, strong } = aListReasons(list, side);
    if (!reasons.length) continue;
    const scripts = [...new Set(list.map(r => r.script))];
    const hasPrime = list.some(r => (r.script === "PXS1" || r.script === "MORNING") && r.kind.toUpperCase().startsWith("PRIME"));
    const hasBrahmos = list.some(r => r.script === "BRAHMOS");
    const entryRow = ordered.find(r => r.entry != null && r.stop_loss != null && r.kind.toUpperCase().startsWith("PRIME"))
      ?? ordered.find(r => r.entry != null && r.stop_loss != null && r.script !== "RT") ?? ordered.find(r => r.entry != null && r.stop_loss != null) ?? ordered[0];
    const risk = entryRow.entry && entryRow.stop_loss ? Math.abs(entryRow.entry - entryRow.stop_loss) / entryRow.entry * 100 : null;
    items.push({
      key, symbol, side, time: entryRow.bar_time, qualifiedAt, scripts: scripts.map(x => SCRIPT_SHORT[x]), count: scripts.length,
      hasPrime, hasBrahmos, reasons, entry: entryRow.entry, stop_loss: entryRow.stop_loss, target1: entryRow.target1,
      kinds: [...new Set(ordered.map(r => r.kind))], tier: strong ? "A" : "B", riskPct: risk,
      noiseSl: risk != null && risk < NOISE_SL_PCT, sector: sectorOf(symbol), sectorFull: false,
      late: istMinutes(qualifiedAt) > LATE_FROM,
      weakSide: side === "SELL" && !list.some(r => r.kind.toUpperCase().includes("TOP PICK")),
      topPick: list.some(r => r.kind.toUpperCase().includes("TOP PICK") || r.kind.toUpperCase().startsWith("BOTH")),
    });
  }
  const rank = (i: AListItem) => (i.late ? 2 : 0) + (i.weakSide ? 1 : 0);
  // Best first (backtest): TOP PICK / BOTH, then exactly 3 scripts (+0.65%), then 4 scripts (+0.41%), then MM + PX.
  const prio = (i: AListItem) => (i.topPick ? 0 : i.count === 3 ? 1 : i.count >= 4 ? 2 : 3);
  const sorted = items.sort((a, b) => rank(a) - rank(b) || prio(a) - prio(b) || Date.parse(a.qualifiedAt) - Date.parse(b.qualifiedAt) || a.symbol.localeCompare(b.symbol));
  // Max SECTOR_CAP per sector and side: the rest stay visible but are marked "sector full".
  const seen = new Map<string, number>();
  for (const item of sorted) {
    if (!item.sector) continue;
    const k = `${item.sector}|${item.side}`;
    const n = (seen.get(k) ?? 0) + 1;
    seen.set(k, n);
    item.sectorFull = n > SECTOR_CAP;
  }
  return sorted;
}

/** Warning text when the A-LIST is (almost) one-sided: one wrong market direction then hits every trade. */
export function aListWarning(items: AListItem[]): string | null {
  const buys = items.filter(i => i.side === "BUY").length;
  const sells = items.length - buys;
  if (items.length < 6) return null;
  if (buys / items.length >= 0.9) return `Sab BUY hain (${buys} BUY / ${sells} SELL) · ek hi taraf ka bet, Nifty direction check karo, kam stocks lo`;
  if (sells / items.length >= 0.9) return `Sab SELL hain (${sells} SELL / ${buys} BUY) · ek hi taraf ka bet, Nifty direction check karo, kam stocks lo`;
  return null;
}

export type RtItem = { row: PineRow; repeats: number; cluster: boolean };

/** Rest-Then-Run: one line per stock and side (first signal), repeats counted; 5+ stocks in one candle = market-wide move. */
export function dedupeRt<T extends PineRow>(rows: T[]): { row: T; repeats: number; cluster: boolean }[] {
  const ordered = [...rows].sort((a, b) => Date.parse(b.bar_time) - Date.parse(a.bar_time));
  const first = new Map<string, { row: T; repeats: number }>();
  for (const row of [...ordered].reverse()) {
    const key = `${row.symbol}|${row.kind.toUpperCase().endsWith("SELL") ? "SELL" : "BUY"}`;
    const hit = first.get(key);
    if (hit) hit.repeats += 1; else first.set(key, { row, repeats: 0 });
  }
  const perBar = new Map<string, number>();
  for (const { row } of first.values()) perBar.set(row.bar_time, (perBar.get(row.bar_time) ?? 0) + 1);
  return [...first.values()]
    .map(v => ({ ...v, cluster: (perBar.get(v.row.bar_time) ?? 0) >= 5 }))
    .sort((a, b) => Date.parse(b.row.bar_time) - Date.parse(a.row.bar_time));
}

// ---- COMBO (A+ / A) -------------------------------------------------------------------------
// Same rules as the "Prime Scanner COMBO" Pine script, BUY only, from today's PT signals + PX / Morning rows:
//  - A+ = PT BUY + PX BUY (PRIME / S1 / TOP PICK) + Morning BUY (PRIME / S1 / BOTH) on the same stock today.
//  - A  = PT BUY + PX BUY, both done by the 09:30 candle (Morning has not joined yet).
// 30-session replay: PT + PX + MM BUY gave +0.45% average close; PT before ~09:35 was clearly better than later.
export const COMBO_A_BY = 9 * 60 + 30;
export const COMBO_LATE_PT = 9 * 60 + 35;

export type ComboInfo = {
  symbol: string; grade: "A+" | "A";
  ptTime: string; pxTime: string; mmTime: string | null; completedAt: string;
  px: string; mm: string | null; late: boolean;
};

const comboKind = (row: PineRow) => {
  const kind = row.kind.toUpperCase();
  if (!kind.includes("BUY")) return null;
  return primeTag(row);
};

export function buildCombo(rows: PineRow[], pt: PtFull[] = []): Map<string, ComboInfo> {
  const earliest = (a: string | undefined, b: string) => (a == null || Date.parse(b) < Date.parse(a) ? b : a);
  const ptAt = new Map<string, string>();
  for (const s of pt) {
    if (s.signal_state !== "CONFIRMED" || s.signal_type !== "BUY") continue;
    const t = s.metadata?.full_result?.timestamp ?? s.signal_time;
    if (!t) continue;
    const key = norm(s.symbol);
    ptAt.set(key, earliest(ptAt.get(key), t));
  }
  const px = new Map<string, { t: string; tag: string }>();
  const mm = new Map<string, { t: string; tag: string }>();
  for (const row of rows) {
    if (row.script !== "PXS1" && row.script !== "MORNING") continue;
    const tag = comboKind(row);
    if (!tag) continue;
    const target = row.script === "PXS1" ? px : mm;
    const key = norm(row.symbol);
    const prev = target.get(key);
    if (!prev || Date.parse(row.bar_time) < Date.parse(prev.t)) target.set(key, { t: row.bar_time, tag });
  }
  const latest = (...times: string[]) => times.reduce((a, b) => (Date.parse(b) > Date.parse(a) ? b : a));
  const out = new Map<string, ComboInfo>();
  for (const [symbol, ptTime] of ptAt) {
    const p = px.get(symbol);
    if (!p) continue;
    const m = mm.get(symbol);
    let grade: "A+" | "A" | null = null;
    let completedAt = latest(ptTime, p.t);
    if (m) { grade = "A+"; completedAt = latest(ptTime, p.t, m.t); }
    else if (istMinutes(completedAt) <= COMBO_A_BY) grade = "A";
    if (!grade) continue;
    out.set(symbol, {
      symbol, grade, ptTime, pxTime: p.t, mmTime: m?.t ?? null, completedAt,
      px: p.tag, mm: m?.tag ?? null, late: istMinutes(ptTime) > COMBO_LATE_PT,
    });
  }
  return out;
}

/** Sort key: A+ first, then A, then everything else (stable for the existing ranking). */
export const comboRank = (info: ComboInfo | undefined) => (info ? (info.grade === "A+" ? 0 : 1) : 2);

// ---- ★ -> PT -> S1 --------------------------------------------------------------------------
// Brahmos star (BUY) at or before the PT BUY candle, then a PX / Morning S1 (S1, TOP PICK or BOTH) on a later candle.
// Two entries are shown side by side, each with its own stop / targets:
//  - PT entry (PT candle close): hindsight view, the S1 is not known yet at that time. 29-session replay: T1 first 95%, avg close +1.71% (n=44).
//  - S1 entry (S1 candle close): what you can actually act on. Same replay: T1 first 60%, avg close +0.51% (n=44).
export type PtS1Info = {
  symbol: string; stars: number; starTime: string;
  ptTime: string; ptScore: number | null; ptGrade: string | null;
  ptEntry: number | null; ptStop: number | null; ptT1: number | null; ptT2: number | null;
  s1Time: string; s1Type: "S1" | "TOP PICK" | "BOTH"; s1Script: "PX" | "MM"; s1Head: string;
  s1Entry: number | null; s1Stop: number | null; s1T1: number | null; s1T2: number | null;
  minutesAfter: number;
};

const s1Type = (row: PineRow): "S1" | "TOP PICK" | "BOTH" | null => {
  const kind = row.kind.toUpperCase();
  if (!kind.includes("BUY")) return null;
  if (row.script === "PXS1") return kind.startsWith("TOP PICK") ? "TOP PICK" : kind.startsWith("S1") ? "S1" : null;
  if (row.script === "MORNING") return kind.startsWith("BOTH") ? "BOTH" : kind.startsWith("S1") ? "S1" : null;
  return null;
};

export function buildPtS1(rows: PineRow[], pt: PtFull[] = []): PtS1Info[] {
  const ptBy = new Map<string, { t: string; s: PtFull }>();
  for (const s of pt) {
    if (s.signal_state !== "CONFIRMED" || s.signal_type !== "BUY") continue;
    const t = s.metadata?.full_result?.timestamp ?? s.signal_time;
    if (!t) continue;
    const key = norm(s.symbol);
    const prev = ptBy.get(key);
    if (!prev || Date.parse(t) < Date.parse(prev.t)) ptBy.set(key, { t, s });
  }
  const star = new Map<string, PineRow>();
  const s1 = new Map<string, PineRow[]>();
  for (const row of rows) {
    const key = norm(row.symbol);
    if (row.script === "BRAHMOS") {
      if (!row.kind.toUpperCase().includes("BUY")) continue;
      const prev = star.get(key);
      if (!prev || Date.parse(row.bar_time) < Date.parse(prev.bar_time)) star.set(key, row);
    } else if (s1Type(row)) {
      const list = s1.get(key) ?? [];
      list.push(row);
      s1.set(key, list);
    }
  }
  const out: PtS1Info[] = [];
  for (const [symbol, p] of ptBy) {
    const b = star.get(symbol);
    if (!b || Date.parse(b.bar_time) > Date.parse(p.t)) continue;
    const later = (s1.get(symbol) ?? [])
      .filter(r => Date.parse(r.bar_time) > Date.parse(p.t))
      .sort((x, y) => Date.parse(x.bar_time) - Date.parse(y.bar_time) || (x.script === "PXS1" ? -1 : 1) - (y.script === "PXS1" ? -1 : 1));
    const r = later[0];
    if (!r) continue;
    out.push({
      symbol, stars: starCount(b.note), starTime: b.bar_time,
      ptTime: p.t, ptScore: p.s.score, ptGrade: p.s.grade,
      ptEntry: p.s.entry, ptStop: p.s.stop_loss, ptT1: p.s.target1, ptT2: p.s.target2,
      s1Time: r.bar_time, s1Type: s1Type(r)!, s1Script: r.script === "PXS1" ? "PX" : "MM", s1Head: stripHead(r.note),
      s1Entry: r.entry, s1Stop: r.stop_loss, s1T1: r.target1, s1T2: r.target2,
      minutesAfter: Math.round((Date.parse(r.bar_time) - Date.parse(p.t)) / 60000),
    });
  }
  return out.sort((a, b) => Date.parse(b.s1Time) - Date.parse(a.s1Time));
}
