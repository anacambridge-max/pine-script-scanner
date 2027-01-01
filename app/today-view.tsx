'use client'

import { ReactNode, useState } from "react";
import { priceTrack } from "./lib/price-track";

export type Tag = { text: string; tone: "gold" | "hara" | "muted" | "news" | "info" | "bad" | "good" | "pakka" | "top3"; title?: string };
export type TodayCard = {
  kind: "sis" | "buy" | "sell"; title: string; when: string; symbol: string; tags: Tag[];
  entry: number | null; now: number | null; stop: number | null; target: number | null;
  nowLabel: string; targetLabel: string; pct: number | null; big?: string; bigUp?: boolean;
  left: string; leftBad?: boolean; right: string;
} | { kind: "sis" | "buy" | "sell"; title: string; empty: string };
export type Candidate = {
  id: string; symbol: string; score: number | null; tags: Tag[]; sub: string; time: string;
  entry: number | null; now: number | null; stop: number | null; target: number | null; pct: number | null; weak: boolean; details: ReactNode;
};
export type PaperLine = { name: string; trades: string; avg: number | null; total: number | null; past: string };

const price = (x: number | null) => x == null || !Number.isFinite(x) ? "—" : x.toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const signed = (x: number | null, unit: string) => x == null || !Number.isFinite(x) ? "—" : `${x < 0 ? "−" : "+"}${Math.abs(x).toFixed(2)}${unit}`;
const tone = (x: number | null) => x == null || Math.abs(x) < 0.005 ? "" : x > 0 ? "tUp" : "tDn";

function Tags({ items }: { items: Tag[] }) {
  return <span className="tTags">{items.map(t => <span className={`tTag ${t.tone}`} title={t.title} key={t.text}>{t.text}</span>)}</span>;
}

function Bar({ entry, stop, target, now }: { entry: number | null; stop: number | null; target: number | null; now: number | null }) {
  const t = priceTrack(entry, stop, target, now);
  if (!t) return <span className="tBar" />;
  const cls = t.up ? "up" : "dn";
  return <span className="tBar" aria-hidden="true">
    <i className={`fill ${cls}`} style={{left: `${Math.min(t.entry, t.now)}%`, width: `${Math.abs(t.entry - t.now)}%`}} />
    <i className="mark" style={{left: `${t.entry}%`}} /><i className={`dot ${cls}`} style={{left: `${t.now}%`}} />
  </span>;
}

function Card({ card }: { card: TodayCard }) {
  if ("empty" in card) return <article className={`tCard ${card.kind}`}><div className="tCardTop"><b>{card.title}</b></div><p className="tEmpty">{card.empty}</p></article>;
  const big = card.big ?? signed(card.pct, "%");
  return <article className={`tCard ${card.kind}`}>
    <div className="tCardTop"><b>{card.title}</b><span>{card.when}</span></div>
    <div className="tCardMain"><div><h2>{card.symbol}</h2><Tags items={card.tags} /></div>
      <strong className={card.big ? (card.bigUp ? "tUp" : "tDn") : tone(card.pct)}>{big}</strong></div>
    <dl><div><dt>Entry</dt><dd>{price(card.entry)}</dd></div><div><dt>{card.nowLabel}</dt><dd>{price(card.now)}</dd></div>
      <div><dt>SL</dt><dd>{price(card.stop)}</dd></div><div><dt>{card.targetLabel}</dt><dd>{price(card.target)}</dd></div></dl>
    <Bar entry={card.entry} stop={card.stop} target={card.target} now={card.now} />
    <div className="tCardFoot"><span className={card.leftBad ? "tDn" : ""}>{card.left}</span><span>{card.right}</span></div>
  </article>;
}

function List({ side, rows, empty }: { side: "BUY" | "SELL"; rows: Candidate[]; empty: string }) {
  const [open, setOpen] = useState<string | null>(null);
  const known = rows.filter(r => r.pct != null);
  const up = known.filter(r => r.pct! > 0).length, down = known.filter(r => r.pct! < 0).length;
  return <section className={`tList ${side.toLowerCase()}`} aria-label={`${side} candidates`}>
    <header><h2>{side} candidates</h2>{known.length > 0 && <p>{up} faayde me, {down} nuksan me</p>}</header>
    {rows.length === 0 ? <p className="tEmpty">{empty}</p> : <>
      <div className="tRow tHead" aria-hidden="true"><span /><span>Stock</span><span className="tScore">Score</span><span className="r">Entry</span><span className="r">Abhi</span><span className="r">Faayda / nuksan</span><span className="tLevels">SL se T1 tak</span></div>
      {rows.map((r, i) => <div className={`tItem${r.weak ? " weak" : ""}`} key={r.id}>
        <button type="button" className="tRow" aria-expanded={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)}>
          <span className="tIdx">{i + 1}</span>
          <span className="tName"><b>{r.symbol}<small className="tScoreIn" title="Score">{r.score == null ? "" : Math.round(r.score)}</small></b>{r.tags.length ? <Tags items={r.tags} /> : <span className="tSub">{r.sub}</span>}</span>
          <span className="tScore">{r.score == null ? "—" : Math.round(r.score)}</span>
          <span className="tNum">{price(r.entry)}<small>{r.time}</small></span>
          <span className="tNum now">{price(r.now)}</span>
          <span className={`tPct ${tone(r.pct)}`}>{signed(r.pct, "%")}</span>
          <span className="tLevels"><Bar entry={r.entry} stop={r.stop} target={r.target} now={r.now} /><span className="tEnds"><span title="Stop loss"><em>SL </em>{price(r.stop)}</span><span title="Target 1"><em>T1 </em>{price(r.target)}</span></span></span>
        </button>
        {open === r.id && <div className="tDetails">{r.details}</div>}
      </div>)}
    </>}
  </section>;
}

export function TodayView({ cards, buys, sells, paper, emptyText, onPaper }: {
  cards: TodayCard[]; buys: Candidate[]; sells: Candidate[]; paper: PaperLine[]; emptyText: (side: string) => string; onPaper: () => void;
}) {
  return <div className="tToday">
    <div className="tCards">{cards.map(c => <Card card={c} key={c.kind} />)}</div>
    <div className="tCols">
      <div className="tLeft">
        <List side="BUY" rows={buys} empty={emptyText("BUY")} />
        <section className="tPaper" aria-label="Paper trade record">
          <header><h2>Paper trade record</h2><p>30 Dec se, kharcha kaat kar</p></header>
          <div className="tPaperRow tHead"><span>Signal</span><span>Trades</span><span>Average</span><span>Total</span><span>9 mahine ka backtest</span></div>
          {paper.map(p => <div className="tPaperRow" key={p.name}><b>{p.name}</b><span>{p.trades}</span><span className={tone(p.avg)}>{signed(p.avg, "R")}</span><span className={tone(p.total)}>{signed(p.total, "R")}</span><span>{p.past}</span></div>)}
          <footer>Sirf paper trade. <button type="button" onClick={onPaper}>Har trade dekho</button></footer>
        </section>
      </div>
      <List side="SELL" rows={sells} empty={emptyText("SELL")} />
    </div>
    <p className="tHint">Stock par click karein to clues, candle, volume, HARA, sector aur news khulenge. SELL me bhaav girne par faayda (+) dikhta hai.</p>
  </div>;
}
