// Tags written by the worker as script "SIS": PAKKA, TOP3, CALM and PT9 (the 9 point score). They never change a signal.
import type { PineRow } from "./confluence";

export type TagSide = "BUY" | "SELL";
export type TradeTag = { symbol: string; side: TagSide; kind: "PAKKA" | "TOP3"; at: string; entry: number | null; stop: number | null; t1: number | null; note: string; firstHit: string | null };
export type StockTags = { pakka?: TradeTag; top3?: TradeTag; calm?: { at: string; note: string }; points?: number };

const num = (x: unknown) => (x == null || !Number.isFinite(Number(x)) ? null : Number(x));
const clean = (note: string | null | undefined) => (note ?? "").split(" · ").filter(part => !/^paper /i.test(part)).join(" · ");

export function buildTags(rows: PineRow[]) {
  const bySignal = new Map<string, StockTags>();
  const trades: TradeTag[] = [];
  for (const row of rows) {
    const match = /^(PAKKA|TOP3|CALM|PT9) (BUY|SELL)$/.exec(row.kind.toUpperCase());
    if (row.script !== "SIS" || !match) continue;
    const kind = match[1], side = match[2] as TagSide, key = `${row.symbol}|${side}`;
    const tags = bySignal.get(key) ?? {};
    bySignal.set(key, tags);
    if (kind === "PAKKA" || kind === "TOP3") {
      const tag: TradeTag = { symbol: row.symbol, side, kind, at: row.bar_time, entry: num(row.entry), stop: num(row.stop_loss), t1: num(row.target1), note: clean(row.note), firstHit: row.first_hit ?? null };
      const slot = kind === "PAKKA" ? "pakka" : "top3";
      if (tags[slot] && Date.parse(tags[slot]!.at) <= Date.parse(tag.at)) continue;   // the first one of the day stays
      tags[slot] = tag;
    } else if (kind === "CALM") tags.calm = { at: row.bar_time, note: clean(row.note) };
    else { const n = /^(\d)\/9/.exec(row.note ?? ""); if (n) tags.points = Number(n[1]); }
  }
  for (const tags of bySignal.values()) { if (tags.pakka) trades.push(tags.pakka); if (tags.top3) trades.push(tags.top3); }
  trades.sort((a, b) => (a.kind === b.kind ? Date.parse(a.at) - Date.parse(b.at) : a.kind === "PAKKA" ? -1 : 1));
  return { trades, of: (symbol: string, side: TagSide): StockTags => bySignal.get(`${symbol}|${side}`) ?? {} };
}

// Seconds the newest price is behind, or null when that says nothing: market closed, weekend, or no price of today yet.
// `times` are 1-minute candle starts, so a price is as old as the END of its candle.
export function priceDelay(times: (string | null | undefined)[], now: number): number | null {
  const ist = (ms: number) => new Date(ms + 330 * 60000);
  const clock = ist(now), minutes = clock.getUTCHours() * 60 + clock.getUTCMinutes();
  if (clock.getUTCDay() % 6 === 0 || minutes < 9 * 60 + 18 || minutes >= 15 * 60 + 30) return null;
  const newest = Math.max(...times.map(t => Date.parse(t ?? "")).filter(Number.isFinite), 0);
  if (!newest || ist(newest).toISOString().slice(0, 10) !== clock.toISOString().slice(0, 10)) return null;
  return Math.max(0, Math.round((now - newest - 60000) / 1000));
}
export const STALE_AFTER = 120;
