// SIS / SWING panel data, built from today's pine_signals rows (script = "SIS"). Pure functions, no React.
import type { PineRow } from "./confluence";

export type SisSide = "BUY" | "SELL";
export type SisGrade = "PICK" | "SWING" | "NAZAR" | "SIS";
export type SisItem = {
  symbol: string; side: SisSide; grade: SisGrade;
  rank: number | null; vol: number | null; risk: number | null; sisOk: boolean; hara: boolean | null;   // HARA done when the entry candle closed (null = not recorded)
  barTime: string; entry: number | null; stop: number | null; t1: number | null; t2: number | null;
  firstHit?: string | null;   // T1 | SL | AMBIGUOUS | NONE, measured by the worker on candles (LTP alone forgets a stop that was hit)
  late: boolean;   // swing entry candle closed after 09:30 (backtest: only the 09:30 entries had an edge)
};

const num = (x: unknown) => (x == null || Number.isNaN(Number(x)) ? null : Number(x));

export function parseSisNote(note: string | null | undefined) {
  const text = note ?? "";
  const rank = /rank\s+(\d+)/i.exec(text);
  const vol = /vol\s+([\d.]+)x/i.exec(text);
  const risk = /risk\s+([\d.]+)%/i.exec(text);
  return {
    rank: rank ? Number(rank[1]) : null,
    vol: vol ? Number(vol[1]) : null,
    risk: risk ? Number(risk[1]) : null,
    sisOk: /SIS\s*✓/.test(text),
    hara: /HARA\s*✓/.test(text) ? true : /HARA\s*✗/.test(text) ? false : null,
  };
}

// Minutes since midnight (IST) of the candle START of a row.
const startMinutes = (iso: string) => {
  const parts = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(new Date(iso));
  const h = Number(parts.find(p => p.type === "hour")?.value ?? 0) % 24;
  return h * 60 + Number(parts.find(p => p.type === "minute")?.value ?? 0);
};

const sideOf = (kind: string): SisSide | null => (/BUY$/.test(kind) ? "BUY" : /SELL$/.test(kind) ? "SELL" : null);

export function buildSisPanel(rows: PineRow[]) {
  const mine = rows.filter(r => r.script === "SIS");
  const group = new Map<string, { sis?: PineRow; swing?: PineRow; pick?: PineRow }>();
  for (const row of mine) {
    const side = sideOf(row.kind.toUpperCase());
    if (!side) continue;
    const key = `${row.symbol}|${side}`;
    const g = group.get(key) ?? {};
    const kind = row.kind.toUpperCase();
    if (kind.startsWith("SIS PICK")) g.pick = row;
    else if (kind.startsWith("SWING")) g.swing = row;
    else if (kind.startsWith("SIS")) g.sis = row;
    group.set(key, g);
  }
  const item = (symbol: string, side: SisSide, grade: SisGrade, row: PineRow, g: { sis?: PineRow }): SisItem => {
    const info = parseSisNote(row.note);
    const sisInfo = g.sis ? parseSisNote(g.sis.note) : info;
    return {
      symbol, side, grade,
      rank: info.rank ?? sisInfo.rank, vol: info.vol ?? sisInfo.vol, risk: info.risk, sisOk: info.sisOk || !!g.sis, hara: info.hara,
      barTime: row.bar_time, entry: num(row.entry), stop: num(row.stop_loss), t1: num(row.target1), t2: num(row.target2),
      firstHit: row.first_hit ?? null,
      late: grade === "PICK" || grade === "SWING" ? startMinutes(row.bar_time) > 9 * 60 + 25 : false,
    };
  };
  const picks: SisItem[] = [], swings: SisItem[] = [], nazar: SisItem[] = [], others: SisItem[] = [];
  for (const [key, g] of group) {
    const [symbol, side] = key.split("|") as [string, SisSide];
    if (g.pick) picks.push(item(symbol, side, "PICK", g.pick, g));
    else if (g.swing) swings.push(item(symbol, side, "SWING", g.swing, g));
    else if (g.sis) {
      const it = item(symbol, side, "NAZAR", g.sis, g);
      (it.rank != null && it.rank <= 20 ? nazar : others).push(it);
    }
  }
  const byTime = (a: SisItem, b: SisItem) => Date.parse(a.barTime) - Date.parse(b.barTime);
  picks.sort(byTime);
  swings.sort((a, b) => Number(b.sisOk) - Number(a.sisOk) || byTime(a, b));   // bina SIS wale (sabse kamzor) neeche
  nazar.sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99));
  // One label per symbol for the badges in the other panels: PICK > SWING > SIS.
  const badges = new Map<string, { label: string; tone: SisGrade; side: SisSide }>();
  const put = (it: SisItem, label: string) => { if (!badges.has(it.symbol)) badges.set(it.symbol, { label, tone: it.grade, side: it.side }); };
  picks.forEach(it => put(it, it.late ? "SIS PICK LATE" : "SIS PEHLI PASAND"));
  swings.forEach(it => put(it, it.sisOk ? "SWING + SIS" : "SWING"));
  nazar.forEach(it => put(it, "SIS"));
  return { picks, swings, nazar, others, badges };
}

export type SisStatus = { text: string; tone: "go" | "warn" | "bad" | "done" };

// Where the price is now against a swing/pick entry (long or short).
// `now` (ms): the entry is only valid right after the signal candle closes, so 5 minutes later it is over.
export function sisStatus(it: SisItem, ltp: number | null, now?: number): SisStatus {
  if (it.firstHit === "SL" || it.firstHit === "AMBIGUOUS") return { text: "SL lag chuka, trade khatam", tone: "bad" };
  if (ltp == null || it.entry == null || it.stop == null || it.t1 == null) return { text: "LTP nahi mila", tone: "warn" };
  const dir = it.side === "BUY" ? 1 : -1;
  const r = Math.abs(it.entry - it.stop);
  const move = (ltp - it.entry) * dir;
  if ((ltp - it.stop) * dir <= 0) return { text: "SL toot gaya", tone: "bad" };
  if (it.grade === "PICK" && it.late) return { text: "LATE, mat lo", tone: "bad" };
  if (it.t2 != null && (ltp - it.t2) * dir >= 0) return { text: "2R ho gaya: aadha book karo, baaki trail", tone: "done" };
  if ((ltp - it.t1) * dir >= 0) return { text: "1R ho gaya: SL cost par, trail 1R peeche", tone: "done" };
  if (now != null && now > Date.parse(it.barTime) + 10 * 60000) return { text: "Entry ka time nikal gaya, naya mat lo", tone: "warn" };
  if (move > 0.5 * r) return { text: "Entry se aage nikal gaya, chase mat karo", tone: "warn" };
  return { text: it.late ? "Entry zone (late entry, kamzor)" : "Entry zone", tone: it.late ? "warn" : "go" };
}

export type PaperRow = PineRow & { trade_date: string; outcome_status?: string | null };
export type PaperTrade = {
  key: string; day: string; symbol: string; side: SisSide; barTime: string; entry: number | null; stop: number | null;
  late: boolean; hara: boolean | null; r: number | null; state: "closed" | "open" | "missing";
};

// Paper record of SIS PEHLI PASAND. The worker writes "paper +0.85R trail|stop|open" in the note.
// Only 09:30 entries count in the total; an unfinished day (app closed before 15:15) is never counted.
export function buildPaper(rows: PaperRow[]) {
  const trades: PaperTrade[] = [];
  for (const row of rows) {
    const side = sideOf(row.kind.toUpperCase());
    if (!side || !row.kind.toUpperCase().startsWith("SIS PICK")) continue;
    const hit = /paper\s+([+-]\d+(?:\.\d+)?)R\s+(stop|trail|open)/i.exec(row.note ?? "");
    const closed = !!hit && (hit[2].toLowerCase() !== "open" || row.outcome_status === "FINAL");
    trades.push({
      key: `${row.trade_date}|${row.symbol}|${side}`, day: row.trade_date, symbol: row.symbol, side, barTime: row.bar_time,
      entry: num(row.entry), stop: num(row.stop_loss), late: startMinutes(row.bar_time) > 9 * 60 + 25,
      hara: parseSisNote(row.note).hara,
      r: hit ? Number(hit[1]) : null, state: !hit ? "missing" : closed ? "closed" : "open",
    });
  }
  trades.sort((a, b) => Date.parse(b.barTime) - Date.parse(a.barTime));
  const sum = (pick: (t: PaperTrade) => boolean) => {
    const done = trades.filter(t => t.state === "closed" && !t.late && pick(t)).map(t => t.r as number);
    const total = done.reduce((a, b) => a + b, 0);
    return { count: done.length, wins: done.filter(r => r > 0).length, total, avg: done.length ? total / done.length : null };
  };
  return { trades, ...sum(() => true), withHara: sum(t => t.hara === true), noHara: sum(t => t.hara === false) };
}
