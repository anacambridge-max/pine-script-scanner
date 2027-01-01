'use client'

import { useEffect, useMemo, useRef, useState } from "react";
import { DailyContext, MarketContextRow, MovementEvidence, PatternFilter, sectorSupport, confirmedPatternHint, matchesPatternFilter, latestDailyArticle } from "./lib/market-context";
import { selectionRules, compareSelections } from "./lib/trade-selection";
import { buildCommonStockRows } from "./lib/cross-section";
import { marketBreadth, sectorRotation, selectOpeningLeaders } from "./lib/opening-dashboard";
import { signalAlignment } from "./lib/signal-alignment";
import { rankArticleOutlooks } from "./lib/article-outlook";
import { byScore, levelState } from "./lib/level-hit";
import { STALE_AFTER, buildTags, priceDelay } from "./lib/signal-tags";
import { Candidate, TodayCard, TodayView, Tag } from "./today-view";
import { buildPaper, buildSisPanel, sisStatus, PaperRow, SisItem } from "./lib/sis-panel";
import { mergeTvSignals, onBrahmosList, buildConfluence, buildAList, aListWarning, dedupeRt, buildCombo, comboRank, SECTOR_CAP, PineRow, PtFull } from "./lib/confluence";

type HotStock = {
  id: string; trade_date: string; symbol: string; company_name: string | null;
  score: number; technical_score: number; news_score: number; close: number | null;
  change_percent: number | null; volume_multiple: number | null; body_ratio: number | null;
  compression_score: number | null; range_expansion: number | null; breakout_proximity: number | null;
  news_impact: string | null; news_summary: string | null;
  news_source?: string | null; published_ist?: string | null; direction?: string | null;
  news_titles: Array<{title:string;url:string;impact:string}>;
  reasons: string[]; setup: string | null;
};

type PreMarketRow = {
  id: string; snapshot_time: string; symbol: string;
  previous_close: number | null; indicative_price: number | null;
  indicative_gap_pct: number | null; indicative_tradable_qty: number | null;
  buy_qty: number | null; sell_qty: number | null; imbalance_qty: number | null;
  oi_change_pct: number | null; oi_volume: number | null;
  preopen_score: number; preopen_bias: string; reasons: string[];
  source_preopen?: string | null; source_oi?: string | null;
  movement_direction: "UP WATCH" | "DOWN WATCH"; movement_score: number;
  aligned_snapshots: number; observed_snapshots: number;
};

type Signal = {
  id: string; symbol: string; instrument_key: string | null; signal_type: string;
  signal_state: string | null; score: number | null; grade: string | null;
  ltp: number | null; change_percent: number | null; entry: number | null;
  stop_loss: number | null; target1: number | null; target2: number | null;
  risk_reward: number | null; setup: string | null; cash_trend: string | null;
  futures_trend: string | null; oi_setup: string | null; ema20_status: string | null;
  vwap_status: string | null; rvol: number | null; volume_grade: string | null;
  breakout_level: number | null; fo_confirmation: string | null;
  is_active: boolean | null; signal_time: string | null; last_updated: string | null;
  metadata?: { timeframe?: string; company_name?: string; sector?: string; sector_change_percent?: number; sector_rank?: number; sector_rank_type?: string; score_breakdown?: Record<string, unknown>; outcome?: {version?:number; first_hit?: string | null; day_hit?: string | null}; daily_context?: DailyContext; movement_evidence?: MovementEvidence; opening_candle?: {is_opening?: boolean}; full_result?: {timestamp?: string; body_ratio?: number; close_location?: number; range_expansion?: number; prime_score?: number | null} };
};

// Profit/loss of a signal against its entry. SELL gains when the price falls.
/** false = classic PT scanner view (TOP BUY/SELL + Confirmed Signals). true = also show A-LIST, Brahmos, PRIME and RT panels. */
const SHOW_PINE_PANELS = false;

// Candle CLOSE time (IST) for a candle start timestamp: entries are taken at the close of a 5-minute candle.
const hmClose = (iso: string | null) => (iso ? new Date(Date.parse(iso) + 5 * 60000).toLocaleTimeString("en-IN", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false}) : "—");

const pnlPct = (side: string, entry: number | null | undefined, ltp: number | null | undefined) => {
  if (entry == null || ltp == null || !entry) return null;
  const move = (ltp - entry) / entry * 100;
  return side === "SELL" ? -move : move;
};
const pnlTone = (pct: number | null) => pct == null || Math.abs(pct) < 0.005 ? "flat" : pct > 0 ? "profit" : "loss";

const fmt = (value: number | null, digits = 2) =>
  value === null || value === undefined || Number.isNaN(Number(value)) ? "—" : Number(value).toFixed(digits);

const TABS = ["aaj", "signals", "swing", "opening", "news", "paper"] as const;
type Tab = typeof TABS[number];

const timeFmt = (value: string | null) =>
  value ? new Intl.DateTimeFormat("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(new Date(value)) : "—";

const signalClock = (signal: Signal) =>
  timeFmt(signal.signal_time);

export default function Home() {
  type SortKey = "alignment" | "pattern" | "signal_time" | "symbol" | "signal_type" | "timeframe" | "score" | "grade" | "sector" | "sector_rank" | "ltp" | "entry" | "stop_loss" | "target1" | "target2" | "risk_reward" | "rvol" | "breakout_level" | "setup";
  const [signals, setSignals] = useState<Signal[]>([]);
  const [marketContext, setMarketContext] = useState<MarketContextRow[]>([]);
  const [contextError, setContextError] = useState("");
  const contextBySymbol = useMemo(() => new Map(marketContext.map(row => [row.symbol, row])), [marketContext]);
  const sectorBadge = (symbol: string, direction: string) => {
    const context = contextBySymbol.get(symbol)?.sector_context;
    const support = sectorSupport(context, direction);
    return <small className={support.bonus ? "sectorSupport supported" : "sectorSupport"} title={context?.sector_observed_at ? `Sector snapshot ${timeFmt(context.sector_observed_at)} IST` : ""}>{support.label}</small>;
  };
  // Gold NEWS tag: published before the signal. Later headlines are shown too, but muted and marked, because they cannot explain the signal.
  const articleBadge = (symbol: string, cutoff: string | null | undefined) => {
    const evidence = contextBySymbol.get(symbol)?.market_evidence;
    const article = latestDailyArticle(evidence?.daily_articles, cutoff);
    if (article) return <a className="filingTag" href={article.url} target="_blank" rel="noreferrer" title={article.title + " · " + article.source + " · " + article.kind + " · market context only"}>NEWS · {article.source.toUpperCase()}{article.kind === "EARNINGS / RESULTS" ? " · RESULTS" : ""}</a>;
    const limit = Date.parse(cutoff ?? "");
    const items = [...(evidence?.news ?? []), ...(evidence?.daily_articles ?? [])]
      .filter(item => Number.isFinite(Date.parse(item.published_at)) && /^https?:/.test(item.url))
      .sort((a, b) => Date.parse(a.published_at) - Date.parse(b.published_at));
    const before = items.filter(item => Date.parse(item.published_at) <= limit).pop();
    const item = before ?? items[0];
    if (!item || !Number.isFinite(limit)) return null;
    const at = new Date(item.published_at).toLocaleTimeString("en-IN", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false});
    return <a className={`filingTag${before ? "" : " after"}`} href={item.url} target="_blank" rel="noreferrer" title={item.title + " · market context only"}>NEWS {at}{before ? "" : " · signal ke baad"}</a>;
  };
  const patternBadge = (signal: Signal) => {
    const hint = confirmedPatternHint(signal, contextBySymbol.get(signal.symbol)?.daily_context);
    return <>{hint.labels.length > 0 && <small className="sectorSupport">{hint.labels.join(" · ")}</small>}{hint.label && <small className="sectorSupport supported" title={hint.reason ?? ""}>{hint.label}</small>}{hint.label && hint.supporting.length > 0 && <small className="sectorSupport">{hint.supporting.join(" · ")}</small>}</>;
  };
  async function loadMarketContext() {
    try {
      const response = await fetch("/api/market-context", {cache: "no-store"});
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "Market context unavailable");
      setMarketContext(payload.rows ?? []);
      setContextError("");
    } catch (err) {
      setContextError(err instanceof Error ? err.message : "Market context could not refresh");
      setMarketContext([]);
    }
  }
  const [hotStocks, setHotStocks] = useState<HotStock[]>([]);
  const [technicalOnlyRows, setTechnicalOnlyRows] = useState<HotStock[]>([]);
  const [preMarketRows, setPreMarketRows] = useState<PreMarketRow[]>([]);
  const rankedPreMarketRows = [...preMarketRows].sort((a,b) =>
    (b.movement_score * 0.9 + sectorSupport(contextBySymbol.get(b.symbol)?.sector_context, b.movement_direction).bonus + (latestDailyArticle(contextBySymbol.get(b.symbol)?.market_evidence.daily_articles, b.snapshot_time) ? 4 : 0)) -
    (a.movement_score * 0.9 + sectorSupport(contextBySymbol.get(a.symbol)?.sector_context, a.movement_direction).bonus + (latestDailyArticle(contextBySymbol.get(a.symbol)?.market_evidence.daily_articles, a.snapshot_time) ? 4 : 0)));
  const [preMarketSourceCount, setPreMarketSourceCount] = useState(0);
  const [preMarketSnapshotTime, setPreMarketSnapshotTime] = useState<string | null>(null);
  const [preMarketSnapshotCount, setPreMarketSnapshotCount] = useState(0);
  const [preMarketStudyComplete, setPreMarketStudyComplete] = useState(false);
  const [preMarketWindowStart, setPreMarketWindowStart] = useState<string | null>(null);
  const [preMarketWindowEnd, setPreMarketWindowEnd] = useState<string | null>(null);
  const [filter, setFilter] = useState<"ALL" | "BUY" | "SELL">("ALL");
  const [patternFilter, setPatternFilter] = useState<PatternFilter>("ALL");
  const patternOptions: {value: PatternFilter; label: string}[] = [
    {value: "STRONG", label: "Strong combined setups"},
    {value: "MOVERS", label: "All potential movers"},
    {value: "GAINERS", label: "Potential gainers"},
    {value: "LOSERS", label: "Potential losers"},
    {value: "SUPPORTED", label: "Movers + OI/news support"},
    {value: "NR7", label: "NR7"}, {value: "NR4", label: "NR4"},
    {value: "NARROW", label: "Narrow PD range"}, {value: "ALL", label: "All confirmed signals"},
  ];
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState<Tab>("aaj");
  useEffect(() => { try { const saved = window.localStorage.getItem("prime-tab") as Tab | null; if (saved && TABS.includes(saved)) setTab(saved); } catch { /* storage blocked: start on Aaj */ } }, []);
  const openTab = (next: Tab) => { setTab(next); window.scrollTo(0, 0); try { window.localStorage.setItem("prime-tab", next); } catch { /* not remembered, nothing else */ } };
  const [aListAll, setAListAll] = useState(false);
  const [rawOpen, setRawOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [hotError, setHotError] = useState("");
  const [preMarketError, setPreMarketError] = useState("");
  const [health, setHealth] = useState<{status: string; last_run_at: string | null; universe_count: number}>({status: "CHECKING", last_run_at: null, universe_count: 0});
  const [pineSignals, setPineSignals] = useState<PineRow[]>([]);   // every Pine script EXCEPT SIS (existing panels unchanged)
  const [sisRows, setSisRows] = useState<PineRow[]>([]);
  const [paperRows, setPaperRows] = useState<PaperRow[] | null>(null);
  const [livePrices, setLivePrices] = useState<Record<string, {ltp: number; time: string}>>({});
  const [performance, setPerformance] = useState<{tracked:number; complete:number; pending:number; firstHit:{target:number;stop:number;ambiguous:number;neither:number}; medianReturnPct:Record<string,number|null>; scoreBands:Array<{label:string;sample:number;medianReturn60Pct:number|null}>; sufficientSample:boolean} | null>(null);

  async function loadPerformance() {
    try {
      const response = await fetch("/api/performance", { cache: "no-store" });
      if (response.ok) setPerformance(await response.json());
    } catch { /* The scanner remains usable while measurement is unavailable. */ }
  }

  async function loadHealth() {
    try {
      const response = await fetch("/api/health", { cache: "no-store" });
      const payload = await response.json();
      setHealth({status: payload.status || "UNAVAILABLE", last_run_at: payload.last_run_at ?? null, universe_count: Number(payload.universe_count || 0)});
    } catch {
      setHealth({status: "UNAVAILABLE", last_run_at: null, universe_count: 0});
    }
  }
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null);
  const [sort, setSort] = useState<{key: SortKey; dir: "asc" | "desc"}>({ key: "signal_time", dir: "desc" });
  const openingLeaders = useMemo(() => selectOpeningLeaders(marketContext, signals, preMarketRows), [marketContext, signals, preMarketRows]);
  const alignmentFor = (signal: Signal) => signalAlignment(signal, preMarketRows, contextBySymbol.get(signal.symbol));
  const breadth = useMemo(() => marketBreadth(marketContext, health.universe_count || marketContext.length), [marketContext, health.universe_count]);
  const rotatingSectors = useMemo(() => sectorRotation(marketContext), [marketContext]);
  const articleOutlooks = useMemo(() => rankArticleOutlooks(marketContext, preMarketRows, signals), [marketContext, preMarketRows, signals]);
  const articleAwaiting = articleOutlooks.filter(row => !row.direction).length;

  async function loadHotStocks() {
    try {
      const response = await fetch("/api/hot-stocks", { cache: "no-store" });
      const payload = await response.json();
      if (response.ok) {
        setHotError(payload.warning || "");
        setHotStocks(payload.rows ?? []);
        setTechnicalOnlyRows(payload.technical_only_rows ?? []);
      } else {
        setHotError(payload.error || "Unable to load morning watchlists");
      }
    } catch {
      setHotError("Morning watchlists could not refresh; displayed rows may be stale.");
    }
  }

  async function loadPreMarketStudy() {
    try {
      const response = await fetch("/api/pre-market-study", { cache: "no-store" });
      const payload = await response.json();
      if (response.ok) {
        setPreMarketError("");
        setPreMarketRows(payload.rows ?? []);
        setPreMarketSourceCount(Number(payload.source_symbol_count ?? 0));
        setPreMarketSnapshotTime(payload.snapshot_time ?? null);
        setPreMarketSnapshotCount(Number(payload.snapshot_count ?? 0));
        setPreMarketStudyComplete(Boolean(payload.study_complete));
        setPreMarketWindowStart(payload.window_start ?? null);
        setPreMarketWindowEnd(payload.window_end ?? null);
      } else {
        setPreMarketError(payload.error || "Unable to load NSE pre-market study");
      }
    } catch {
      setPreMarketError("NSE study could not refresh; displayed rows may be stale.");
    }
  }

  async function loadLivePrices() {
    try {
      const response = await fetch("/api/live-prices", { cache: "no-store" });
      const payload = await response.json();
      if (response.ok) setLivePrices(payload.prices ?? {});
    } catch {
      // Keep the last prices; LTP simply stays at the last known value.
    }
  }

  async function loadPaper() {
    try {
      const response = await fetch("/api/sis-paper", { cache: "no-store" });
      const payload = await response.json();
      if (response.ok) setPaperRows(payload.rows ?? []);
    } catch {
      // Keep the last good record.
    }
  }

  async function loadPineSignals() {
    try {
      const response = await fetch("/api/pine-signals", { cache: "no-store" });
      const payload = await response.json();
      if (response.ok) {
        const all: PineRow[] = payload.signals ?? [];
        setPineSignals(all.filter(row => row.script !== "SIS"));
        setSisRows(all.filter(row => row.script === "SIS"));
      }
    } catch {
      // Keep the last good rows; the panel shows an empty state if nothing ever loads.
    }
  }

  async function loadSignals() {
    try {
      const response = await fetch("/api/signals?limit=500", { cache: "no-store" });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "Unable to load signals");
      setSignals(payload.signals ?? []);
      setLastRefresh(new Date());
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load signals");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadSignals();
    loadHealth();
    loadHotStocks();
    loadPreMarketStudy();
    loadMarketContext();
    loadPerformance();
    const timer = window.setInterval(loadSignals, 15000);
    loadPineSignals();
    loadPaper();
    const paperTimer = window.setInterval(loadPaper, 60000);
    loadLivePrices();
    const priceTimer = window.setInterval(loadLivePrices, 5000);
    const pineTimer = window.setInterval(loadPineSignals, 15000);
    const healthTimer = window.setInterval(loadHealth, 15000);
    const hotTimer = window.setInterval(loadHotStocks, 30000);
    const preMarketTimer = window.setInterval(loadPreMarketStudy, 30000);
    const contextTimer = window.setInterval(loadMarketContext, 30000);
    const performanceTimer = window.setInterval(loadPerformance, 60000);
    return () => {
      window.clearInterval(timer);
      window.clearInterval(priceTimer);
      window.clearInterval(pineTimer);
      window.clearInterval(paperTimer);
      window.clearInterval(healthTimer);
      window.clearInterval(hotTimer);
      window.clearInterval(preMarketTimer);
      window.clearInterval(contextTimer);
      window.clearInterval(performanceTimer);
    };
  }, []);

  const filtered = useMemo(() => {
    const q = search.trim().toUpperCase();
    const rows = signals.filter((signal) => {
      const sideOk = filter === "ALL" || signal.signal_type.toUpperCase().includes(filter);
      const haystack = [signal.symbol, signal.metadata?.company_name, signal.metadata?.sector, signal.setup].filter(Boolean).join(" ").toUpperCase();
      return sideOk && matchesPatternFilter(signal, contextBySymbol.get(signal.symbol)?.daily_context, patternFilter) && (!q || haystack.includes(q));
    });

    return rows.sort((x, y) => {
      const value = (s: Signal): string | number => {
        switch (sort.key) {
          case "signal_time": return s.signal_time ? new Date(s.signal_time).getTime() : 0;
          case "symbol": return s.symbol;
          case "pattern": { const hint = confirmedPatternHint(s, contextBySymbol.get(s.symbol)?.daily_context); return [...hint.labels, hint.label ?? ""].join(" "); }
          case "alignment": return alignmentFor(s).count;
          case "signal_type": return s.signal_type;
          case "timeframe": return Number(s.metadata?.timeframe ?? 0);
          case "sector": return s.metadata?.sector ?? "";
          case "sector_rank": return s.metadata?.sector_rank ?? 999;
          case "grade": return s.grade ?? "";
          case "setup": return s.setup ?? "";
          default: return Number(s[sort.key] ?? -Infinity);
        }
      };
      const av = value(x), bv = value(y);
      const cmp = typeof av === "string" && typeof bv === "string"
        ? av.localeCompare(bv)
        : Number(av) - Number(bv);
      return sort.dir === "asc" ? cmp : -cmp;
    });
  }, [signals, filter, search, sort, marketContext, preMarketRows, patternFilter]);

  const setSortKey = (key: SortKey) => {
    setSort((current) => current.key === key
      ? { key, dir: current.dir === "asc" ? "desc" : "asc" }
      : { key, dir: key === "signal_time" ? "desc" : "desc" });
  };

  const buys = signals.filter((s) => s.signal_type.toUpperCase().includes("BUY")).length;
  const sells = signals.filter((s) => s.signal_type.toUpperCase().includes("SELL")).length;
  const avgScore = signals.length ? Math.round(signals.reduce((sum, s) => sum + Number(s.score || 0), 0) / signals.length) : 0;
  const topSector = [...signals].filter(s => s.metadata?.sector).sort((a,b) => Number(b.score||0)-Number(a.score||0))[0]?.metadata?.sector;
  const newsBySymbol = useMemo(() => new Map(hotStocks
    .filter(row => row.news_score > 0 && row.published_ist && row.news_summary)
    .map(row => [row.symbol.trim().toUpperCase(), row])), [hotStocks]);


  const preMarketConfirmedRows = useMemo(() => {
    const premarketBySymbol = new Map<string, PreMarketRow>();
    for (const row of preMarketRows) {
      const symbol = String(row.symbol || "").trim().toUpperCase();
      if (symbol && !premarketBySymbol.has(symbol)) {
        premarketBySymbol.set(symbol, row);
      }
    }
    return signals
      .filter(signal => signal.signal_state === "CONFIRMED")
      .filter(signal => premarketBySymbol.has(String(signal.symbol || "").trim().toUpperCase()))
      .filter(signal => {
        const candidate = premarketBySymbol.get(String(signal.symbol || "").trim().toUpperCase())!;
        return candidate.movement_direction === "UP WATCH"
          ? signal.signal_type.toUpperCase().includes("BUY")
          : signal.signal_type.toUpperCase().includes("SELL");
      })
      .map(signal => ({
        signal,
        premarket: premarketBySymbol.get(String(signal.symbol || "").trim().toUpperCase())!,
      }))
      .sort((a, b) => Number(b.signal.score || 0) - Number(a.signal.score || 0));
  }, [preMarketRows, signals]);

  const alignedSymbols = new Set(preMarketConfirmedRows.map(row => String(row.signal.symbol || "").trim().toUpperCase()));
  const isAligned = (symbol: string) => alignedSymbols.has(String(symbol || "").trim().toUpperCase());
  const ltpTag = (symbol: string, side: string, entry: number | null | undefined) => {
    const ltp = livePrices[symbol]?.ltp ?? null;
    const pct = pnlPct(side, entry, ltp);
    // Inline colours: this helper's JSX sits outside the styled-jsx scope, so class CSS would not reach it.
    const tone = pnlTone(pct);
    const color = tone === "profit" ? "#34d399" : tone === "loss" ? "#f87171" : undefined;
    return (
      <span className={`ltpTag ${tone}`} style={{display: "inline-flex", gap: 6, alignItems: "baseline", whiteSpace: "nowrap", color}} title="Last traded price and move since entry (SELL: a falling price is profit)">
        LTP <b style={{color}}>{ltp == null ? "—" : fmt(ltp)}</b>
        {pct != null && <em style={{fontStyle: "normal", fontWeight: 700, color}}>{pct > 0 ? "+" : ""}{fmt(pct)}%</em>}
      </span>
    );
  };

  // COMBO: A+ = PT + PX + Morning BUY, A = PT + PX by 09:30 (same rules as the Pine COMBO script). BUY only.
  const combo = useMemo(() => buildCombo(pineSignals, signals as unknown as PtFull[]), [pineSignals, signals]);
  const comboOf = (symbol: string) => combo.get(String(symbol || "").trim().toUpperCase());
  const comboBadge = (symbol: string) => {
    const info = comboOf(symbol);
    if (!info) return null;
    const hm = hmClose;
    const title = `COMBO ${info.grade} BUY · PT ${hm(info.ptTime)} · PX ${info.px} ${hm(info.pxTime)}${info.mm ? ` · MM ${info.mm} ${hm(info.mmTime)}` : " · MM abhi nahi"} · poora hua ${hm(info.completedAt)} (candle close times)`;
    const plus = info.grade === "A+";
    return (
      <span className="comboBadge" title={title} style={{display: "inline-flex", gap: 4, alignItems: "center", marginLeft: 8}}>
        <span style={{padding: "2px 7px", borderRadius: 5, fontSize: 11, fontWeight: 700, letterSpacing: ".06em", background: plus ? "#facc15" : "#86efac", color: "#111827"}}>{info.grade} BUY</span>
        <small style={{fontSize: 11, opacity: .8}}>{hm(info.ptTime)} · {hm(info.pxTime)}{info.mmTime ? ` · ${hm(info.mmTime)}` : ""}</small>
        {info.late && <span style={{padding: "2px 5px", borderRadius: 6, fontSize: 10, fontWeight: 700, background: "#4b5563", color: "#f9fafb"}} title="PT 09:35 ke baad aaya: backtest me kamzor tha">LATE</span>}
      </span>
    );
  };

  // Every confirmed signal, not only the searched ones: a search must never change the Top BUY / Top SELL cards or their alerts.
  const selectorRows = signals
    .filter(s => s.signal_state === "CONFIRMED" && ["BUY", "SELL"].includes(s.signal_type))
    .map(signal => ({signal, ...selectionRules(signal, contextBySymbol.get(signal.symbol)?.daily_context)}));

  const compareAlignedSelections = (a: typeof selectorRows[number], b: typeof selectorRows[number]) =>
    alignmentFor(b.signal).count - alignmentFor(a.signal).count || compareSelections(a, b);
  // COMBO A+ first, then A, then the PT score. News and clues (then candle quality, SL, volume) only break equal scores.
  // News/article stocks: a stock with a timely article (Moneycontrol/Upstox) that also has a signal goes above
  // same-grade stocks without one (the article must be published before the signal, same rule as the badge).
  const hasArticle = (signal: Signal) => latestDailyArticle(contextBySymbol.get(signal.symbol)?.market_evidence.daily_articles, signal.signal_time) ? 0 : 1;
  const allBuys = selectorRows.filter(x => x.signal.signal_type === "BUY")
    .sort((a, b) => comboRank(comboOf(a.signal.symbol)) - comboRank(comboOf(b.signal.symbol)) || byScore(a, b) || hasArticle(a.signal) - hasArticle(b.signal) || compareAlignedSelections(a, b));
  const allSells = selectorRows.filter(x => x.signal.signal_type === "SELL").sort((a, b) => byScore(a, b) || hasArticle(a.signal) - hasArticle(b.signal) || compareAlignedSelections(a, b));
  const shownIds = new Set(filtered.map(signal => signal.id));
  const topBuys = allBuys.filter(item => shownIds.has(item.signal.id)).slice(0, 10);
  // The Confirmed Signals table shows only strong scores (85 and above).
  const tableRows = filtered.filter(signal => Number(signal.score ?? 0) >= 85);
  const topSells = allSells.filter(item => shownIds.has(item.signal.id)).slice(0, 10);

  // TOP BUY / TOP SELL cards: the same selection rules as always, decided from the first two 5m candles
  // (09:15 and 09:20, both closed by 09:25). Later signals never replace the card. If nothing qualified that
  // early, the card falls back to all of today's signals.
  const TOP_CARD_LAST_CANDLE = 9 * 60 + 20;
  const candleMinutes = (signal: Signal) => {
    const iso = (signal.metadata as {full_result?: {timestamp?: string}} | undefined)?.full_result?.timestamp ?? signal.signal_time;
    if (!iso) return Infinity;
    const parts = new Intl.DateTimeFormat("en-GB", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false}).formatToParts(new Date(iso));
    return (Number(parts.find(p => p.type === "hour")?.value) % 24) * 60 + Number(parts.find(p => p.type === "minute")?.value);
  };
  // Backtest (Apr-Dec 2026): BUY candles from 09:35 on averaged -0.11R, so they are shown last and dimmed. Ranking itself is unchanged.
  const lateBuy = (signal: Signal) => candleMinutes(signal) >= 9 * 60 + 35;
  const shownBuys = [...topBuys].sort((a, b) => Number(lateBuy(a.signal)) - Number(lateBuy(b.signal)));
  const frozenTop = (rows: typeof selectorRows) => {
    const early = rows.filter(row => candleMinutes(row.signal) <= TOP_CARD_LAST_CANDLE);
    return (early.length ? early : rows)[0];
  };

  // Brahmos / Prime confluence for labels and the BRAHMOS V9 highlight.
  const confluence = useMemo(() => buildConfluence(pineSignals, signals), [pineSignals, signals]);
  const confOf = (symbol: string) => confluence.get(String(symbol || "").trim().toUpperCase());
  // The Mac app window cannot save downloads itself; it exposes pywebview's save_export, which saves to ~/Downloads.
  const [exportMsg, setExportMsg] = useState("");
  const downloadExcel = async (event: React.MouseEvent, days: string) => {
    const api = (window as unknown as {pywebview?: {api?: {save_export?: (d: string) => Promise<{ok: boolean; path?: string; error?: string}>}}}).pywebview?.api;
    if (!api?.save_export) return; // normal browser: the link downloads the file
    event.preventDefault();
    setExportMsg("Excel ban raha hai…");
    try {
      const result = await api.save_export(days);
      setExportMsg(result.ok ? `Saved: ${result.path}` : `Excel nahi bana: ${result.error}`);
    } catch {
      setExportMsg("Excel nahi bana: app se save nahi hua");
    }
  };
  // TOP BUY card is LOCKED once chosen: among COMBO (A+/A) BUY stocks completed by the 09:30 candle (closes 09:35)
  // the best-ranked one; if none by then, the earliest to complete afterwards. Later signals never replace it.
  // Before 09:35 IST it is only the best so far. No A+/A at all: the old rule.
  const CARD_DECIDE_START = 9 * 60 + 30;
  const istMin = (iso: string) => { const parts = new Intl.DateTimeFormat("en-GB", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false}).formatToParts(new Date(iso)); return (Number(parts.find(p => p.type === "hour")?.value) % 24) * 60 + Number(parts.find(p => p.type === "minute")?.value); };
  const comboMinutes = (symbol: string) => { const t = comboOf(symbol)?.completedAt; return t ? istMin(t) : Infinity; };
  const comboBuys = allBuys.filter(item => comboOf(item.signal.symbol));
  const lockedByCutoff = comboBuys.filter(item => comboMinutes(item.signal.symbol) <= CARD_DECIDE_START);
  const lockedPick = lockedByCutoff[0]
    ?? [...comboBuys].sort((a, b) => comboMinutes(a.signal.symbol) - comboMinutes(b.signal.symbol))[0];
  const cardBuy = lockedPick ?? frozenTop(allBuys);
  const nowIstMin = (() => { const parts = new Intl.DateTimeFormat("en-GB", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false}).formatToParts(new Date()); return (Number(parts.find(p => p.type === "hour")?.value) % 24) * 60 + Number(parts.find(p => p.type === "minute")?.value); })();
  const cardTentative = !!lockedPick && nowIstMin < 9 * 60 + 35;
  // No PT SELL yet (or PT rows missing): fall back to the best Pine SELL (TOP PICK > PRIME > S1, earliest first).
  const sellRank = (kind: string) => (kind.startsWith("TOP PICK") ? 0 : kind.startsWith("PRIME") ? 1 : 2);
  const pineSell = pineSignals
    .filter(row => (row.script === "PXS1" || row.script === "MORNING") && /SELL$/.test(row.kind.toUpperCase()))
    .sort((a, b) => sellRank(a.kind) - sellRank(b.kind) || Date.parse(a.bar_time) - Date.parse(b.bar_time))[0];
  const cardSell = frozenTop(allSells) ?? (pineSell ? ({
    signal: {symbol: pineSell.symbol, signal_type: "SELL", signal_state: "CONFIRMED", entry: pineSell.entry, stop_loss: pineSell.stop_loss, target1: pineSell.target1, target2: pineSell.target2, ltp: pineSell.price},
    tier: `${pineSell.kind} · Pine signal`, reasons: [],
  }) as unknown as typeof selectorRows[number] : undefined);
  // FINAL CONFIRMATION panel: top 3 of the existing BUY ranking (A+/A only), each with a plain checklist.
  const marketOk = breadth.label !== "BROAD DECLINE";
  const marketBear = breadth.label === "BROAD DECLINE";
  const confirmOrder = lockedPick ? [lockedPick, ...comboBuys.filter(item => item !== lockedPick)] : comboBuys;
  const ptHit = (signal: Signal) => signal.metadata?.outcome?.day_hit ?? signal.metadata?.outcome?.first_hit;
  const confirmRows = confirmOrder.slice(0, 3).map(item => {
    const sg = item.signal; const sym = sg.symbol;
    const info = comboOf(sym)!; const align = alignmentFor(sg);
    let entry = Number(sg.entry), sl = Number(sg.stop_loss), t1 = Number(sg.target1);
    let slSource = "PT";
    let pxHit: string | null | undefined;
    const ptSlPct = entry ? Math.abs(entry - sl) / entry * 100 : 0;
    if (ptSlPct > 2.5) { // PT stop too wide: use the PX BUY levels (same stock, usually a tighter stop)
      const px = pineSignals.filter(r => r.script === "PXS1" && r.symbol === sym && /BUY$/.test(r.kind.toUpperCase()) && r.entry && r.stop_loss)
        .sort((a, b) => Date.parse(a.bar_time) - Date.parse(b.bar_time))[0];
      if (px && Math.abs(px.entry! - px.stop_loss!) / px.entry! * 100 < ptSlPct) { entry = px.entry!; sl = px.stop_loss!; t1 = px.target1 ?? t1; slSource = "PX"; pxHit = px.first_hit; }
    }
    const slPct = entry ? Math.abs(entry - sl) / entry * 100 : 0;
    const ltp = livePrices[sym]?.ltp ?? null;
    const pct = pnlPct("BUY", entry, ltp);
    const early = candleMinutes(sg) <= 9 * 60 + 25;
    const news = hasArticle(sg) === 0;
    const stars = confOf(sym)?.stars ?? 0;
    const { brokeSl, pastT1 } = levelState("BUY", ltp, sl, t1, slSource === "PX" ? pxHit : ptHit(sg));
    const checks = [
      {label: `PT ${fmt(sg.score, 0)}`, ok: true, note: "PT BUY confirmed"},
      {label: "PX", ok: !!info.px, note: "PX BUY"},
      {label: "Morning", ok: !!info.mm, note: "Morning Movers BUY"},
      {label: stars ? `Brahmos ${"★".repeat(stars)}` : "Brahmos", ok: stars > 0, note: "Brahmos V9 star"},
      {label: "News", ok: news, note: "Timely article before the signal"},
      {label: "OI/Pre-mkt", ok: align.count > 0, note: align.labels.join(", ") || "no pre-market/OI/sector match"},
      {label: "Early", ok: early, note: "Combo candle by 09:25 start (best part of the day in the backtest)"},
      {label: `Market ${marketOk ? "ok" : "weak"}`, ok: marketOk, note: `Breadth: ${breadth.label}${breadth.ratio == null ? "" : ` (A:D ${breadth.ratio.toFixed(2)})`}. BUY needs the market not in a broad decline`},
      {label: `SL ${fmt(slPct)}%${slSource === "PX" ? " (PX)" : ""}`, ok: slPct <= 2.5, note: slSource === "PX" ? "PT stop was too wide, PX stop used" : "Stoploss distance 2.5% or less"},
    ];
    const okCount = checks.filter(ch => ch.ok).length;
    const old = !!(sg.metadata as {full_result?: {backfilled?: boolean}} | undefined)?.full_result?.backfilled;
    const mustHave = !old && info.px && early && slPct <= 2.5 && !pastT1 && !brokeSl && marketOk;
    const verdict = mustHave && okCount >= 5 ? "BUY" : "WAIT";
    const reason = brokeSl ? "SL toot chuka" : !marketOk ? "market kamzor (broad decline)" : pastT1 ? "T1 ho chuka, naya entry mat lo" : old ? "purana signal, baad me bhara gaya" : !early ? "late signal, edge kam" : slPct > 2.5 ? "SL bada" : verdict === "BUY" ? "entry zone me" : "confirmation kam";
    return {symbol: sym, signalTime: sg.signal_time, entry, sl, t1, slPct, ltp, pct: pnlPct("BUY", entry, ltp), checks, okCount, verdict, reason};
  });
  const brahmosRows = [...confluence.values()].filter(c => c.brahmos)
    .sort((a, b) => (a.tier === "A" ? 0 : 1) - (b.tier === "A" ? 0 : 1) || Date.parse(b.brahmos!.bar_time) - Date.parse(a.brahmos!.bar_time));
  const rtItems = dedupeRt(pineSignals.filter(row => row.script === "RT" && row.kind.toUpperCase().includes("MOVE")));
  const rtRows = rtItems.map(item => item.row);
  // Brahmos V9 list = stocks with a Brahmos setup (watch) or a Brahmos signal today. ANY signal on one of them is flagged.
  const bv9 = (symbol: string) => onBrahmosList(confOf(symbol));
  const sisPanel = useMemo(() => buildSisPanel(sisRows), [sisRows]);
  const signalTags = useMemo(() => buildTags(sisRows), [sisRows]);
  const paper = useMemo(() => buildPaper(paperRows ?? []), [paperRows]);
  const rText = (r: number) => `${r > 0 ? "+" : ""}${r.toFixed(2)}R`;
  // Highlight for any stock that has a SIS / SWING / SIS PEHLI PASAND signal today (shown next to the symbol everywhere).
  const sisBadge = (symbol: string) => {
    const b = sisPanel.badges.get(symbol);
    if (!b) return null;
    return <span className={`sisBadge ${b.tone.toLowerCase()}`} title="SIS / SWING signal aaj is stock par aaya hai (neeche SIS · SWING panel dekho)">{b.label} {b.side}</span>;
  };
  const haraBadge = (symbol: string) => sisPanel.hara.get(symbol)?.map(x =>
    <span className={`haraBadge ${x.ended ? "no" : "yes"}`} key={x.side} title="HARA: PDH/PDL ke paar, naya high/low, 2x volume, VWAP aur 20 EMA ke sahi taraf. Akela HARA entry nahi hai (9 mahine: BUY -0.03R, SELL -0.02R).">{x.ended ? <>HARA {x.side} {x.at ? hmClose(x.at) : ""} · toota {x.ended}</> : <>HARA ✓ {x.side}{x.at ? ` ${hmClose(x.at)}` : ""}</>}</span>);
  // Written later from filled candles (app opened late or the Mac was asleep): the entry price is long gone.
  const isBackfilled = (signal: Signal) => !!(signal.metadata as {full_result?: {backfilled?: boolean}} | undefined)?.full_result?.backfilled;
  const backfilledSymbols = new Set(signals.filter(isBackfilled).map(s => s.symbol));
  const backfillBadge = (symbol: string) => backfilledSymbols.has(symbol)
    ? <span className="backfillBadge" title="App late khuli thi ya Mac so raha tha. Ye PT signal baad me candles se bhara gaya hai: is bhaav par ab trade nahi.">PURANA SIGNAL</span> : null;
  const pakkaBadge = (symbol: string) => signalTags.trades.filter(t => t.symbol === symbol).map(t =>
    <span className={`tTag solo ${t.kind === "PAKKA" ? "pakka" : "top3"}`} title={t.note} key={t.kind + t.side}>{t.kind === "PAKKA" ? "PAKKA" : "TOP 3 VOL"} {t.side} {hmClose(t.at)}</span>);
  const bv9Badge = (symbol: string) => <>{backfillBadge(symbol)}{pakkaBadge(symbol)}{haraBadge(symbol)}{brahmosOnlyBadge(symbol)}{sisBadge(symbol)}</>;
  const brahmosOnlyBadge = (symbol: string) => {
    const c = confOf(symbol);
    if (!onBrahmosList(c)) return null;
    return <span className="brahmosBadge" style={{marginLeft: 8, padding: "2px 6px", borderRadius: 6, fontSize: 10, fontWeight: 700, letterSpacing: ".06em", background: "#fb923c", color: "#111827"}} title="Brahmos V9 signal fired today">BRAHMOS V9{c?.stars ? " " + "★".repeat(c.stars) : ""}</span>;
  };
  const sisRow = (it: SisItem) => {
    const ltp = livePrices[it.symbol]?.ltp ?? null;
    const pct = pnlPct(it.side, it.entry, ltp);
    const st = sisStatus(it, ltp, Date.now());
    const r = it.entry != null && it.stop != null ? Math.abs(it.entry - it.stop) : null;
    const sideCls = it.side.toLowerCase();
    return (
      <div className={`sisRow ${it.grade.toLowerCase()} ${sideCls}${it.late || (it.grade === "SWING" && !it.sisOk) ? " weak" : ""}`} key={`${it.symbol}|${it.side}|${it.grade}`}>
        <div className="sisWho">
          <div className="sisName"><strong>{it.symbol}</strong><span className={`sisSide ${sideCls}`}>{it.side}</span>{it.grade === "PICK" && !it.late && <span className="sisStar">★ PEHLI PASAND</span>}{it.hara != null && <span className={`haraBadge ${it.hara ? "yes" : "no"}`} title="HARA entry candle tak ban chuka tha ya nahi">{it.hara ? "HARA ✓" : "HARA ✗"}</span>}{articleBadge(it.symbol, it.barTime)}</div>
          <div className="sisMeta"><span>{hmClose(it.barTime)}</span><span>Vol rank {it.rank ?? "—"}</span>{it.vol != null && <span>{it.vol.toFixed(1)}× vol</span>}<span className={it.sisOk ? "ok" : "no"}>{it.sisOk ? "SIS ✓" : "SIS ✗"}</span>{it.late && <span className="no" title="Backtest: 09:30 ke baad ki entry kamzor rahi">LATE</span>}</div>
        </div>
        <div className="sisLevels">
          <div><label>ENTRY</label><b>{fmt(it.entry)}</b></div>
          <div><label>STOP{it.risk != null ? ` · ${it.risk.toFixed(2)}%` : ""}</label><b className="neg">{fmt(it.stop)}</b></div>
          <div><label>1R</label><b className="pos">{fmt(it.t1)}</b></div>
          <div><label>2R</label><b className="pos">{fmt(it.t2)}</b></div>
        </div>
        <div className={`sisStatus ${st.tone}`}>
          <b>{st.text}</b>
          <span className={`ltpTag ${pnlTone(pct)}`}>LTP {ltp == null ? "—" : fmt(ltp)}{pct != null && <em>{pct > 0 ? " +" : " "}{fmt(pct)}%</em>}</span>
        </div>
      </div>
    );
  };
  const clock = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false});

  const commonStockRows = useMemo(() => buildCommonStockRows(signals, [
    {name: "PRE-MARKET MOVEMENT WATCH", symbols: preMarketRows.map(row => row.symbol)},
    {name: "PRE-MARKET × ALIGNED CONFIRMED", symbols: preMarketConfirmedRows.map(row => row.signal.symbol)},
    {name: "TODAY'S HOT STOCKS", symbols: hotStocks.map(row => row.symbol)},
    {name: "TECHNICAL ONLY", symbols: technicalOnlyRows.map(row => row.symbol)},
    {name: "TOP BUY CANDIDATES", symbols: topBuys.map(row => row.signal.symbol)},
    {name: "TOP SELL CANDIDATES", symbols: topSells.map(row => row.signal.symbol)},
  ]), [signals, preMarketRows, preMarketConfirmedRows, hotStocks, technicalOnlyRows, topBuys, topSells]);

  const columns: { key: SortKey; label: string; align?: "right" }[] = [
    { key: "signal_time", label: "TIME" },
    { key: "symbol", label: "SYMBOL" },
    { key: "pattern", label: "PATTERN / POTENTIAL MOVE" },
    { key: "alignment", label: "CLUES" },
    { key: "signal_type", label: "SIGNAL" },
    { key: "score", label: "SCORE", align: "right" },
    { key: "ltp", label: "SIGNAL CLOSE", align: "right" },
    { key: "entry", label: "ENTRY", align: "right" },
    { key: "stop_loss", label: "SL", align: "right" },
    { key: "target1", label: "T1", align: "right" },
    { key: "target2", label: "T2", align: "right" },
    { key: "risk_reward", label: "R:R", align: "right" },
    { key: "rvol", label: "RVOL", align: "right" },
    { key: "breakout_level", label: "BREAKOUT", align: "right" },
    { key: "setup", label: "SETUP" },
  ];

  const sortIcon = (key: SortKey) => sort.key !== key ? "↕" : sort.dir === "asc" ? "↑" : "↓";

  // SELL side of the confirmation panel: top 3 of the SELL ranking with the mirror checklist. No Telegram for SELL
  // (the 30-session backtest found no stable edge for PT + PX SELL).
  const confirmSells = allSells.slice(0, 3).map(item => {
    const sg = item.signal; const sym = sg.symbol;
    let entry = Number(sg.entry), sl = Number(sg.stop_loss), t1 = Number(sg.target1);
    let slSource = "PT";
    const ptSlPct = entry ? Math.abs(sl - entry) / entry * 100 : 0;
    const pxRows = pineSignals.filter(r => r.script === "PXS1" && r.symbol === sym && /SELL$/.test(r.kind.toUpperCase()) && r.entry && r.stop_loss)
      .sort((a, b) => Date.parse(a.bar_time) - Date.parse(b.bar_time));
    if (ptSlPct > 2.5 && pxRows[0] && Math.abs(pxRows[0].stop_loss! - pxRows[0].entry!) / pxRows[0].entry! * 100 < ptSlPct) {
      entry = pxRows[0].entry!; sl = pxRows[0].stop_loss!; t1 = pxRows[0].target1 ?? t1; slSource = "PX";
    }
    const slPct = entry ? Math.abs(sl - entry) / entry * 100 : 0;
    const ltp = livePrices[sym]?.ltp ?? null;
    const pct = pnlPct("SELL", entry, ltp);
    const early = candleMinutes(sg) <= 9 * 60 + 25;
    const { brokeSl, pastT1 } = levelState("SELL", ltp, sl, t1, slSource === "PX" ? pxRows[0]?.first_hit : ptHit(sg));
    const sellMarketOk = breadth.label !== "BROAD ADVANCE";
    const checks = [
      {label: `PT ${fmt(sg.score, 0)}`, ok: true, note: "PT SELL confirmed"},
      {label: "PX sell", ok: pxRows.length > 0, note: "PX PRIME/S1 SELL"},
      {label: "Early", ok: early, note: "SELL candle by 09:25 start"},
      {label: `Market ${sellMarketOk ? "ok" : "strong"}`, ok: sellMarketOk, note: `Breadth: ${breadth.label}. SELL needs the market not in a broad advance`},
      {label: `SL ${fmt(slPct)}%${slSource === "PX" ? " (PX)" : ""}`, ok: slPct <= 2.5, note: "Stoploss distance 2.5% or less"},
    ];
    const okCount = checks.filter(ch => ch.ok).length;
    const verdict = pxRows.length > 0 && slPct <= 2.5 && sellMarketOk && !pastT1 && !brokeSl && okCount >= 4 ? "SELL" : "WAIT";
    const reason = brokeSl ? "SL toot chuka" : pastT1 ? "T1 ho chuka, naya entry mat lo" : !sellMarketOk ? "market strong (broad advance)" : !early ? "late signal" : verdict === "SELL" ? "entry zone me" : "confirmation kam";
    return {symbol: sym, signalTime: sg.signal_time, entry, sl, t1, slPct, ltp, pct, checks, okCount, verdict, reason};
  });

  // TELEGRAM (only these three): FINAL BUY (confirmation panel verdict BUY), TOP BUY (locked card, after 09:35) and
  // ALIGNED confirmations. Sent through the Mac app (window.pywebview.api.telegram), which dedupes per day and sends
  // with the bot in the app's .env. In a normal browser nothing is sent. Only weekdays 09:15-15:30 IST.
  const tgSent = useRef<Set<string>>(new Set());
  useEffect(() => {
    const api = (window as unknown as {pywebview?: {api?: {telegram?: (key: string, text: string) => Promise<{ok: boolean}>}}}).pywebview?.api;
    if (!api?.telegram) return;
    const now = new Date();
    const ist = new Date(now.toLocaleString("en-US", {timeZone: "Asia/Kolkata"}));
    const minutes = ist.getHours() * 60 + ist.getMinutes();
    if (ist.getDay() === 0 || ist.getDay() === 6 || minutes < 9 * 60 + 15 || minutes > 15 * 60 + 30) return;
    const day = new Intl.DateTimeFormat("en-CA", {timeZone: "Asia/Kolkata"}).format(now);
    const send = (key: string, text: string) => {
      const k = `${day}|${key}`;
      if (tgSent.current.has(k)) return;
      tgSent.current.add(k);
      api.telegram!(k, text).catch(() => tgSent.current.delete(k));
    };
    const lvl = (e: number | null | undefined, sl: number | null | undefined, t1: number | null | undefined) =>
      `Entry ${fmt(e ?? null)} | SL ${fmt(sl ?? null)} | T1 ${fmt(t1 ?? null)}`;
    for (const c of confirmRows) {
      if (c.verdict !== "BUY") continue;
      const grade = comboOf(c.symbol)?.grade ?? "";
      send(`final|${c.symbol}`, `📝 SIRF PAPER TRADE\n🟢 FINAL BUY: ${c.symbol} (${grade})\n${lvl(c.entry, c.sl, c.t1)}\nSL ${fmt(c.slPct)}% · ${c.okCount}/${c.checks.length} confirmations\n${c.checks.filter(ch => ch.ok).map(ch => ch.label).join(", ")}`);
    }
    if (cardBuy && !cardTentative && lockedPick) {
      const sg = cardBuy.signal;
      send(`top|${sg.symbol}`, `📝 SIRF PAPER TRADE\n⭐ TOP BUY (locked): ${sg.symbol} (${comboOf(sg.symbol)?.grade ?? ""})\n${lvl(sg.entry, sg.stop_loss, sg.target1)}`);
    }
    for (const {signal, premarket} of preMarketConfirmedRows) {
      send(`aligned|${signal.symbol}|${signal.signal_type}`, `${signal.signal_type === "BUY" ? "🟢" : "🔴"} ALIGNED ${signal.signal_type}: ${signal.symbol}\nScore ${fmt(signal.score, 0)} · pre-open ${premarket.movement_direction}\n${lvl(signal.entry, signal.stop_loss, signal.target1)}`);
    }
  }, [confirmRows, cardBuy, cardTentative, lockedPick, preMarketConfirmedRows]); // eslint-disable-line react-hooks/exhaustive-deps


  // ---- "Aaj" tab: three cards and two lists, all from the rankings above ----
  const NEWS_TITLE = "Signal se pehle khabar aayi thi. Stock kholne par link milega.";
  const newsBefore = (symbol: string, cutoff: string | null | undefined) => {
    const evidence = contextBySymbol.get(symbol)?.market_evidence;
    const limit = Date.parse(cutoff ?? "");
    return !!latestDailyArticle(evidence?.daily_articles, cutoff)
      || [...(evidence?.news ?? []), ...(evidence?.daily_articles ?? [])].some(item => Date.parse(item.published_at) <= limit && /^https?:/.test(item.url));
  };
  const allBackfilled = signals.length > 0 && signals.every(isBackfilled);
  const tagsFor = (symbol: string, side: "BUY" | "SELL", signalTime: string | null | undefined, old = false): Tag[] => {
    const out: Tag[] = [];
    const grade = side === "BUY" ? comboOf(symbol)?.grade : undefined;
    if (grade) out.push({text: grade, tone: "gold", title: grade === "A+" ? "PT + PX + Morning teeno BUY" : "PT + PX dono BUY"});
    const extra = signalTags.of(symbol, side);
    if (extra.pakka) out.unshift({text: `PAKKA ${hmClose(extra.pakka.at)}`, tone: "pakka", title: `${extra.pakka.note}. Ye ${hmClose(extra.pakka.at)} par pakka hua, signal ke bhaav par nahi. Paper entry ${fmt(extra.pakka.entry)}`});
    if (extra.top3) out.push({text: "Top 3 Vol", tone: "top3", title: `09:25 par 3 sabse kamzor stock me, bhaari volume. ${extra.top3.note}`});
    const hara = sisPanel.hara.get(symbol)?.find(x => x.side === side);
    if (hara) out.push(hara.ended ? {text: `HARA toota ${hara.ended}`, tone: "muted"} : {text: `HARA ✓${hara.at ? ` ${hmClose(hara.at)}` : ""}`, tone: "hara"});
    const pick = sisPanel.picks.find(x => x.symbol === symbol && x.side === side);
    const swing = sisPanel.swings.find(x => x.symbol === symbol && x.side === side);
    if (pick && !pick.late) out.push({text: "★ SIS", tone: "gold", title: "SIS Pehli Pasand"});
    else if (swing || pick) out.push({text: swing?.sisOk || pick ? "Swing + SIS" : "Swing", tone: "info"});
    if (extra.calm) out.push({text: "Calm", tone: "info", title: `${extra.calm.note}. Combined V3 nahi, PX ke BUY par`});
    if (extra.points != null) out.push({text: `${extra.points}/9`, tone: extra.points <= 3 ? "bad" : "muted", title: "9 point score signal ke waqt. 0 se 3 kamzor: 9 mahine me average -0.10R"});
    if (newsBefore(symbol, signalTime)) out.push({text: "News", tone: "news", title: NEWS_TITLE});
    if (old && !allBackfilled) out.push({text: "Purana", tone: "muted", title: "App late khuli thi, ye signal baad me bhara gaya. Is bhaav par ab trade nahi."});
    return out;
  };
  const candidate = (item: typeof selectorRows[number], side: "BUY" | "SELL"): Candidate => {
    const sg = item.signal;
    const now = livePrices[sg.symbol]?.ltp ?? null;
    const hit = String(ptHit(sg) ?? "").toUpperCase();
    const late = side === "BUY" && lateBuy(sg);
    const tags = tagsFor(sg.symbol, side, sg.signal_time, isBackfilled(sg));
    if (["STOP", "SL", "AMBIGUOUS"].includes(hit)) tags.unshift({text: "SL lag chuka", tone: "bad"});
    if (["TARGET", "T1"].includes(hit)) tags.unshift({text: "T1 ho gaya", tone: "good"});
    if (late) tags.push({text: "Late", tone: "muted", title: "9 mahine ka backtest: 09:35 ke baad ke BUY average -0.11R"});
    const align = alignmentFor(sg);
    const full = (sg.metadata as {full_result?: {timestamp?: string; prime_score?: number}} | undefined)?.full_result;
    return {
      id: sg.id, symbol: sg.symbol, score: full?.prime_score ?? sg.score, tags, weak: late,
      sub: sg.metadata?.sector?.replace(/^NIFTY (.)(.*)$/, (_, a: string, b: string) => a + (b.length > 2 ? b.toLowerCase() : b)) ?? sg.metadata?.company_name ?? "", time: hmClose(full?.timestamp ?? null),
      entry: sg.entry, now, stop: sg.stop_loss, target: sg.target1, pct: pnlPct(side, sg.entry, now),
      details: <>
        <p><b>{sg.metadata?.company_name ?? sg.symbol}</b> <span>{item.tier === "CLEAN SETUP" ? "Clean setup: mazboot candle, SL 2% ke andar, RVOL 2× se zyada" : "Review setup: pehle chart dekho"}</span></p>
        <div className="tChips"><span className="clue">{align.count}/4 clues</span>{[...align.labels, ...item.reasons.filter(reason => !reason.toLowerCase().includes("unavailable"))].map((text, i) => <span key={`${i}${text}`}>{text}</span>)}</div>
        <div className="tBadges">{side === "BUY" && comboBadge(sg.symbol)}{bv9Badge(sg.symbol)}{isAligned(sg.symbol) && <span className="alignedBadge">ALIGNED</span>}{sectorBadge(sg.symbol, sg.signal_type)}{patternBadge(sg)}{articleBadge(sg.symbol, sg.signal_time)}</div>
      </>,
    };
  };
  const todayIso = new Intl.DateTimeFormat("en-CA", {timeZone: "Asia/Kolkata"}).format(new Date());
  const paperToday = (set: string, symbol: string) => paper.trades.find(t => t.day === todayIso && t.set === set && t.symbol === symbol);
  const paperText = (t: ReturnType<typeof paperToday>) => {
    if (!t) return "Paper trade abhi nahi";
    if (t.state === "skipped") return "Paper: signal pakka hone se pehle SL ya T1 lag gaya";
    const at = `Paper entry ${hmClose(t.barTime)}`;
    return t.r == null ? `${at}, result baaki` : `${at}, ${t.r < 0 ? "−" : "+"}${Math.abs(t.r).toFixed(2)}R ${t.state === "closed" ? "poora" : "chal raha"}`;
  };
  const topCard = (side: "BUY" | "SELL", item: typeof selectorRows[number] | undefined): TodayCard => {
    const kind = side === "BUY" ? "buy" as const : "sell" as const;
    if (!item) return {kind, title: `Top ${side}`, empty: `Abhi koi ${side} signal nahi. Pehle signal 09:20 ke baad aate hain.`};
    const sg = item.signal;
    const now = livePrices[sg.symbol]?.ltp ?? null;
    const { brokeSl, pastT1 } = levelState(side, now, Number(sg.stop_loss), Number(sg.target1), ptHit(sg));
    const score = (sg.metadata as {full_result?: {prime_score?: number}} | undefined)?.full_result?.prime_score ?? sg.score;
    const trade = paperToday(`TOP ${side}`, sg.symbol);
    const entry = trade && !trade.oldRule && trade.entry != null ? trade.entry : sg.entry;   // card and paper record show one entry
    return {
      kind, title: `Top ${side}`, symbol: sg.symbol, tags: tagsFor(sg.symbol, side, sg.signal_time, isBackfilled(sg)),
      when: side === "BUY" ? (cardTentative ? "Abhi badal sakta hai, 09:35 par fix" : lockedPick ? "09:35 par fix" : "Bina A+/A combo") : "09:25 par fix",
      entry, now, stop: sg.stop_loss, target: sg.target1, nowLabel: "Abhi", targetLabel: "T1", pct: pnlPct(side, entry, now),
      left: brokeSl ? "SL lag chuka" : pastT1 ? "T1 ho gaya" : score == null ? "" : `Score ${Math.round(Number(score))}`, leftBad: brokeSl,
      right: paperText(trade),
    };
  };
  const pickNow = sisPanel.picks.find(x => !x.late) ?? sisPanel.picks[0];
  const sisCard: TodayCard = !pickNow ? {kind: "sis", title: "SIS Pehli Pasand", empty: "Aaj abhi koi pick nahi. Average 2 din me ek aata hai, 09:30 par."} : (() => {
    const now = livePrices[pickNow.symbol]?.ltp ?? null;
    const status = sisStatus(pickNow, now, Date.now());
    const stopped = pickNow.firstHit === "SL" || pickNow.firstHit === "AMBIGUOUS";
    const trade = paperToday("SIS", pickNow.symbol);
    const done = trade?.state === "closed" && trade.r != null ? trade.r : null;
    const more = sisPanel.picks.length - 1;
    return {
      kind: "sis" as const, title: "SIS Pehli Pasand", when: `${hmClose(pickNow.barTime)} entry${pickNow.late ? ", late" : ""}${more ? `, ${more} aur` : ""}`, symbol: pickNow.symbol,
      tags: [...(pickNow.hara == null ? [] : [{text: pickNow.hara ? "HARA ✓" : "HARA ✗", tone: pickNow.hara ? "hara" as const : "muted" as const}]), {text: `${pickNow.side}${pickNow.rank == null ? "" : `, volume rank ${pickNow.rank}`}`, tone: "muted" as const},
        ...(newsBefore(pickNow.symbol, pickNow.barTime) ? [{text: "News", tone: "news" as const, title: NEWS_TITLE}] : [])],
      entry: pickNow.entry, now: stopped ? pickNow.stop : now, stop: pickNow.stop, target: pickNow.t1, nowLabel: stopped ? "Exit" : "Abhi", targetLabel: "1R",
      pct: pnlPct(pickNow.side, pickNow.entry, stopped ? pickNow.stop : now), big: done == null ? undefined : rText(done).replace("-", "−"), bigUp: (done ?? 0) > 0,
      left: status.text, leftBad: status.tone === "bad", right: pickNow.risk == null ? "" : `Risk ${pickNow.risk.toFixed(2)}%`,
    };
  })();
  const paperLines = ([["SIS Pehli Pasand", paper, "+0.24R (100 trades)"], ["Top BUY", paper.topBuy, "−0.06R (182)"], ["Top SELL", paper.topSell, "−0.03R (178)"], ["PAKKA", paper.pakka, "+0.23R (93)"], ["Top 3 Vol SELL", paper.top3, "+0.08R (173)"]] as const)
    .map(([name, x, past]) => ({name, trades: name.startsWith("Top BUY") || name === "Top SELL" ? String(x.count) : `${x.count} / 30`, avg: x.avg, total: x.count ? x.total : null, past}));
  const swingCount = sisPanel.picks.length + sisPanel.swings.length + sisPanel.nazar.length + signalTags.trades.length;
  const tabList: [Tab, string, number | null][] = [["aaj", "Aaj", null], ["signals", "Sab signals", signals.length], ["swing", "SIS aur Swing", swingCount], ["opening", "Opening movers", openingLeaders.length], ["news", "News aur studies", null], ["paper", "Paper record", null]];
  const marketWord = breadth.label === "BROAD DECLINE" ? "Market kamzor" : breadth.label === "BROAD ADVANCE" ? "Market mazboot" : "Market mila-jula";
  const delay = priceDelay(Object.values(livePrices).map(p => p.time), Date.now());
  const stale = delay != null && delay > STALE_AFTER;
  const live = health.status === "LIVE" && !stale;
  const oldCount = signals.filter(isBackfilled).length;

  return (
    <main className="page">
      <header className="tTop">
        <h1>Prime Scanner</h1>
        <span className={`tLive${live ? " on" : stale ? " stale" : ""}`} title={health.last_run_at ? "Worker heartbeat " + timeFmt(health.last_run_at) : "No verified worker heartbeat"}>{live ? "Live" : stale ? "Bhaav ruka hua" : health.status === "IDLE" ? "Market band" : `Worker ${health.status}`}</span>
        {breadth.covered > 0 && <div className="tMarket"><span>{marketWord}</span><b className="tUp">{breadth.advances} up</b><span className="tBreadth"><i style={{width: `${breadth.advances / breadth.covered * 100}%`}} /><i style={{width: `${breadth.declines / breadth.covered * 100}%`}} /></span><b className="tDn">{breadth.declines} down</b>
          {rotatingSectors[0] && <span className="tSector">Sabse tez: <b>{rotatingSectors[0].sector.replace(/^NIFTY /, "")} {rotatingSectors[0].change >= 0 ? "+" : ""}{fmt(rotatingSectors[0].change)}%</b></span>}</div>}
        <div className="tTools">
          <input type="search" aria-label="Stock, company ya sector dhoondho" placeholder="Stock dhoondho" value={search} onChange={e => setSearch(e.target.value)} />
          <details className="tExcel"><summary>Excel</summary><div>
            <a href="/api/export?days=1" download onClick={e => downloadExcel(e, "1")}>Aaj</a>
            <a href="/api/export?days=7" download onClick={e => downloadExcel(e, "7")}>Last 7 din</a>
            <a href="/api/export?days=all" download onClick={e => downloadExcel(e, "all")}>Sab din</a>
          </div></details>
        </div>
      </header>
      {exportMsg && <p className="tExportMsg" role="status">{exportMsg}</p>}
      <nav className="tTabs" aria-label="Dashboard">{tabList.map(([key, label, count]) => <button type="button" key={key} aria-current={tab === key ? "page" : undefined} onClick={() => openTab(key)}>{label}{count ? <small>{count}</small> : null}</button>)}</nav>
      {error && <div className="error" role="alert">{error} · Displayed signals may be stale.</div>}
      {hotError && <div className="error" role="alert">{hotError}</div>}
      {preMarketError && <div className="error" role="alert">{preMarketError}</div>}
      {contextError && <div className="error" role="alert">{contextError}</div>}
      {stale && <div className="tStale" role="alert"><b>Bhaav {Math.floor(delay! / 60)} minute se purana hai.</b> Is par trade mat lijiye, chart par bhaav dekhein. App Upstox se dobara judte hi ye hat jayega.</div>}
      {oldCount > 0 && <div className="tOld"><b>{allBackfilled ? "Ye purane signals hain." : `${oldCount} purane signals hain.`}</b> App late chali ya Mac so raha tha, isliye ye baad me bhare gaye. In entry bhaav par ab trade nahi.</div>}
      {patternFilter !== "ALL" && tab === "aaj" && <div className="tOld">Filter laga hai: {patternOptions.find(option => option.value === patternFilter)?.label}. <button type="button" onClick={() => setPatternFilter("ALL")}>Hatao</button></div>}
      {filter !== "ALL" && tab === "aaj" && <div className="tOld">Sirf {filter} dikh rahe hain. <button type="button" onClick={() => setFilter("ALL")}>Dono dikhao</button></div>}

      {tab === "aaj" && <TodayView cards={[sisCard, topCard("BUY", cardBuy), topCard("SELL", cardSell)]} buys={shownBuys.map(item => candidate(item, "BUY"))} sells={topSells.map(item => candidate(item, "SELL"))} paper={paperLines}
        emptyText={side => loading ? "Signals aa rahe hain…" : search || filter !== "ALL" || patternFilter !== "ALL" ? `Is search ya filter me koi ${side} nahi.` : `Abhi koi ${side} signal nahi. Signals 09:20 se 10:00 ke beech aate hain.`} onPaper={() => openTab("paper")} />}

      {tab === "signals" && <>
      <section className="cards">
        <div className="card"><div className="cardTop"><span>CONFIRMED TODAY</span><span className="miniIcon">◷</span></div><strong>{signals.length}</strong><small>5-minute signals</small></div>
        <div className="card buy"><div className="cardTop"><span>BUY CONFIRMED</span><span className="miniIcon">↗</span></div><strong>{buys}</strong><small>PDH close-break</small></div>
        <div className="card sell"><div className="cardTop"><span>SELL CONFIRMED</span><span className="miniIcon">↘</span></div><strong>{sells}</strong><small>PDL close-break</small></div>
        <div className="card"><div className="cardTop"><span>AVG SCORE</span><span className="miniIcon">★</span></div><strong>{avgScore}</strong><small>{topSector ? `Top signal sector: ${topSector}` : "Waiting for sector data"}</small></div>
      </section>

      <section className="toolbar">
        <div className="toolbarLeft">
          <div className="tabs">{(["ALL", "BUY", "SELL"] as const).map((item) => (
            <button key={item} className={filter === item ? "tab active" : "tab"} onClick={() => setFilter(item)}>
              {item === "ALL" ? "ALL" : item}
            </button>
          ))}</div>
          <div className="modePill" title="New signals require strong candle, range expansion and EMA alignment. Scores are setup rankings, not win probabilities."><span className="greenDot" /> F&O · 5M · FIRST BREAK · 2× VOL</div>
        </div>
        <label className="patternFilter">Pattern filter<select aria-label="Pattern filter" value={patternFilter} onChange={event => setPatternFilter(event.target.value as PatternFilter)}>{patternOptions.map(option => <option key={option.value} value={option.value}>{option.label} ({signals.filter(signal => matchesPatternFilter(signal, contextBySymbol.get(signal.symbol)?.daily_context, option.value)).length})</option>)}</select></label>
      </section>
      <p className="filterExplanation">{filtered.length} of {signals.length} confirmed signals match{patternFilter === "STRONG" ? " · completed PDH/PDL break + compression/trend context · RVOL ≥3× · candle body ≥65% · directional close location ≥80%" : ` · ${patternOptions.find(option => option.value === patternFilter)?.label}`}. Filters narrow setup candidates; top-mover accuracy is not yet validated.</p>

      <section className="confirmWrap" aria-label="Final buy confirmation">
        <div className="confirmHead"><div><span className="deskKicker">FINAL CONFIRMATION</span><h2>BUY / SELL final checklist <span className="paperTag">SIRF PAPER TRADE</span></h2><p>Har side ke top 3 stock. BUY ya SELL likha aaye tab bhi asli paisa nahi: 9 mahine ke test me iska pakka fayda nahi nikla.</p></div></div>
        <div className={`confirmTone ${marketBear ? "bear" : breadth.label === "BROAD ADVANCE" ? "bull" : ""}`}>Market: <b>{breadth.label}</b> · {breadth.advances} up / {breadth.declines} down{breadth.ratio == null ? "" : ` (A:D ${breadth.ratio.toFixed(2)})`}{marketBear ? " — BUY par WAIT, SELL side dekho" : ""}</div>
        {confirmRows.length ? confirmRows.map((c, idx) => (
          <div className={`confirmRow ${c.verdict === "BUY" ? "go" : "wait"}`} key={c.symbol}>
            <div className="confirmWho">
              <span className="confirmRank">{idx + 1}</span>
              <div><strong>{c.symbol}</strong>{comboBadge(c.symbol)}{bv9Badge(c.symbol)}{articleBadge(c.symbol, c.signalTime)}
                <small>Entry {fmt(c.entry)} · SL {fmt(c.sl)} ({fmt(c.slPct)}%) · T1 {fmt(c.t1)}</small></div>
            </div>
            <div className="confirmChecks">{c.checks.map(ch => <span key={ch.label} className={ch.ok ? "ok" : "no"} title={ch.note}>{ch.ok ? "✓" : "✗"} {ch.label}</span>)}</div>
            <div className="confirmVerdict"><b>{c.verdict === "BUY" ? "BUY" : "WAIT"}</b><small>{c.okCount}/{c.checks.length} · {c.reason}</small>
              <span className={`ltpTag ${pnlTone(c.pct)}`}>LTP {c.ltp == null ? "—" : fmt(c.ltp)}{c.pct != null && <em>{c.pct > 0 ? " +" : " "}{fmt(c.pct)}%</em>}</span></div>
          </div>
        )) : <div className="deskEmpty">Abhi koi A+/A BUY nahi: pehle PT + PX (+ Morning) ka confirmation chahiye.</div>}
        <div className="confirmSellHead">SELL side (top 3)</div>
        {confirmSells.length ? confirmSells.map((c, idx) => (
          <div className={`confirmRow ${c.verdict === "SELL" ? "sell" : "wait"}`} key={c.symbol}>
            <div className="confirmWho"><span className="confirmRank">{idx + 1}</span><div><strong>{c.symbol}</strong>{bv9Badge(c.symbol)}{articleBadge(c.symbol, c.signalTime)}<small>Entry {fmt(c.entry)} · SL {fmt(c.sl)} ({fmt(c.slPct)}%) · T1 {fmt(c.t1)}</small></div></div>
            <div className="confirmChecks">{c.checks.map(ch => <span key={ch.label} className={ch.ok ? "ok" : "no"} title={ch.note}>{ch.ok ? "✓" : "✗"} {ch.label}</span>)}</div>
            <div className="confirmVerdict"><b>{c.verdict}</b><small>{c.okCount}/{c.checks.length} · {c.reason}</small>
              <span className={`ltpTag ${pnlTone(c.pct)}`}>LTP {c.ltp == null ? "—" : fmt(c.ltp)}{c.pct != null && <em>{c.pct > 0 ? " +" : " "}{fmt(c.pct)}%</em>}</span></div>
          </div>
        )) : <div className="deskEmpty">Abhi koi SELL signal nahi.</div>}
        <div className="deskFoot">Backtest (April–December 2026, entry jab PT aur PX dono aa chuke hon): BUY April–September −0.08R (383 trades), October–December +0.05R (191 trades), T1 pehle 51–57%. SELL +0.06R (341) aur −0.15R (161). Pehle yahan likha ~69% galat tha. 5-min candle close time (IST).</div>
      </section>

      {SHOW_PINE_PANELS && (<>
      {(() => {
        const aList = buildAList(pineSignals, symbol => contextBySymbol.get(symbol)?.sector_context?.sector ?? null);
        const aWarn = aListWarning(aList);
        const A_TOP_N = 10;
        const shownAList = aListAll ? aList : aList.slice(0, A_TOP_N);
        const pnls = aList.map(i => pnlPct(i.side, i.entry, livePrices[i.symbol]?.ltp ?? null)).filter((x): x is number => x != null);
        const pnlAvg = pnls.length ? pnls.reduce((a, b) => a + b, 0) / pnls.length : null;
        const pnlUp = pnls.filter(x => x > 0).length;
        const adverse = pnlAvg != null && pnls.length >= 8 && pnlAvg < -0.3;
        return (
          <section className="pinePanel aListPanel" aria-label="A-LIST">
            <div className="pinePanelHead"><strong>A-LIST · pehle yahan dekho</strong><span>A {aList.filter(i => i.tier === "A").length} · B {aList.filter(i => i.tier === "B").length}</span></div>
            <small className="pinePanelHint">A = 3+ scripts agree ya TOP PICK/BOTH · B = MM + PX saath · 09:45 ke baad LATE (dim), 12:00 ke baad hide · SELL kamzor · T1 par book karo, din bhar hold mat karo</small>
            {pnlAvg != null && <small className="pinePanelHint">Abhi entry ke hisaab se: {pnlUp}/{pnls.length} upar · avg {pnlAvg >= 0 ? "+" : ""}{fmt(pnlAvg)}%</small>}
            {adverse && <div className="aListWarn">⚠ A-LIST ka avg entry se neeche hai ({fmt(pnlAvg!)}%): aaj market ulta chal raha hai, nayi entry mat lo ya size chhota rakho</div>}
            {aWarn && <div className="aListWarn">⚠ {aWarn}</div>}
            {aList.length === 0 && <div className="tvEmpty">Abhi koi stock A-LIST ke rule par nahi aaya.</div>}
            <div className="aListGrid">
              {shownAList.map(item => (
                <div key={item.key} className={`tvCard ${item.side === "BUY" ? "buy" : "sell"}${bv9(item.symbol) ? " bv9" : ""}${item.sectorFull ? " sectorFull" : ""}${item.tier === "B" ? " tierB" : ""}${item.late || item.weakSide ? " dimmed" : ""}`}>
                  <div className="tvTop">
                    <span className="tvTime">{clock(item.time)}</span>
                    <strong className="tvSym">{item.symbol}</strong>
                    <span className={`tvChip ${item.side === "BUY" ? "buy" : "sell"}`}>{item.side}</span>
                    <span className={`aListTier ${item.tier}`} title={item.tier === "A" ? "3+ scripts agree ya TOP PICK/BOTH: backtest me sabse achha" : "MM + PX saath: backtest me achha"}>{item.tier}</span>
                    {bv9Badge(item.symbol)}
                    {item.sectorFull && <span className="aListTag" title={`${item.sector}: pehle ${SECTOR_CAP} stocks le chuke ho`}>SECTOR FULL</span>}
                    {item.late && <span className="aListTag noise" title="09:45 ke baad qualify hua: backtest me ye signals kamzor the">LATE</span>}
                    {item.weakSide && <span className="aListTag" title="SELL signals me backtest me edge nahi mila">SELL WEAK</span>}
                    {item.noiseSl && <span className="aListTag noise" title="SL 0.5% se chhota: 5m candle ke noise me hit ho sakta hai">NOISE SL</span>}
                    <span className="tvLtp">{ltpTag(item.symbol, item.side, item.entry)}</span>
                  </div>
                  <div className="tvMid">
                    <span className="aListWhy">{item.reasons.join(" · ")} <em>({item.scripts.join(" + ")})</em></span>
                    <span className="tvNums">
                      <span>Entry <b>{item.entry == null ? "—" : fmt(item.entry)}</b></span>
                      <span>SL <b>{item.entry && item.stop_loss ? `${fmt(Math.abs(item.entry - item.stop_loss) / item.entry * 100)}%` : "—"}</b></span>
                      <span>T1 <b>{item.target1 == null ? "—" : fmt(item.target1)}</b></span>
                    </span>
                  </div>
                </div>
              ))}
            </div>
            {aList.length > A_TOP_N && <button type="button" className="rawToggle" onClick={() => setAListAll(v => !v)}>{aListAll ? `Sirf top ${A_TOP_N} dikhao` : `Baaki ${aList.length - A_TOP_N} bhi dikhao (kam priority)`}</button>}
          </section>
        );
      })()}

      <button type="button" className="rawToggle" onClick={() => setRawOpen(v => !v)}>{rawOpen ? "Kachcha signals chhupao (Brahmos / PRIME / RT)" : "Kachcha signals dikhao (Brahmos / PRIME / RT list)"}</button>
      {rawOpen && <>
      <section className={`pinePanel brahmosPanel`} aria-label="Brahmos V9">
        <div className="pinePanelHead"><strong>BRAHMOS V9 · 5m (till 09:45)</strong><span>{brahmosRows.length} signals</span></div>
        <small className="pinePanelHint">Any signal on a stock from this list is highlighted as BRAHMOS V9 · verify against TradingView before entry</small>
        {brahmosRows.length === 0 ? (
          <div className="selectorEmpty">No Brahmos signal yet today. Signals are only taken until 09:45.</div>
        ) : (
          <div className="pineRows">
            {brahmosRows.map(c => {
              const row = c.brahmos!;
              return (
                <div key={row.id} className={`pineRow brahmos brahmosList${c.tier === "A" ? " confluenceHot" : ""}${isAligned(row.symbol) ? " aligned" : ""}`}>
                  <span className="pineTime">{clock(row.bar_time)}</span>
                  <strong>{row.symbol}{isAligned(row.symbol) && <span className="alignedBadge">ALIGNED</span>}</strong>
                  <span className="pineKind" title={row.note ?? ""}>{c.tier === "A" ? c.label : "BRAHMOS only"}{c.stars ? " · " + "★".repeat(c.stars) : ""}</span>
                  <span>Entry <b>{row.entry == null ? "—" : fmt(row.entry)}</b></span>
                  <span>SL <b>{row.stop_loss == null ? "—" : fmt(row.stop_loss)}</b></span>
                  <span>T1 <b>{row.target1 == null ? "—" : fmt(row.target1)}</b></span>
                  <span>T2 <b>{row.target2 == null ? "—" : fmt(row.target2)}</b></span>
                  {ltpTag(row.symbol, "BUY", row.entry)}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {(() => {
        const merged = mergeTvSignals(pineSignals, signals as never[])
          .sort((x, y) => (bv9(y.symbol) ? 1 : 0) - (bv9(x.symbol) ? 1 : 0) || (y.star ? 1 : 0) - (x.star ? 1 : 0) || Date.parse(y.time) - Date.parse(x.time));
        const title = "PRIME SCANNER · TradingView labels · 5m";
        const cols = [
          {side: "BUY" as const, label: "▲ BUY", rows: merged.filter(m => m.side === "BUY")},
          {side: "SELL" as const, label: "▼ SELL", rows: merged.filter(m => m.side === "SELL")},
        ];
        return (
          <section className="pinePanel" aria-label={title}>
            <div className="pinePanelHead"><strong>{title}</strong><span>{merged.length} signals</span></div>
            <small className="pinePanelHint">Same labels as the Pine script · amber = TOP PICK / BOTH · orange bar = Brahmos V9 signal stock · verify against TradingView before entry</small>
            <div className="tvCols">
              {cols.map(col => (
                <div key={col.side} className="tvCol">
                  <div className={`tvColHead ${col.side === "BUY" ? "buy" : "sell"}`}><span>{col.label}</span><span>{col.rows.length}</span></div>
                  {col.rows.length === 0 && <div className="tvEmpty">No {col.side} signal yet today.</div>}
                  {col.rows.map(m => (
                    <div key={m.key} className={`tvCard ${col.side === "BUY" ? "buy" : "sell"}${bv9(m.symbol) ? " bv9" : ""}${isAligned(m.symbol) ? " al" : ""}`}>
                      <div className="tvTop">
                        <span className="tvTime">{clock(m.time)}</span>
                        <strong className="tvSym">{m.symbol}</strong>
                        {bv9Badge(m.symbol)}
                        {isAligned(m.symbol) && <span className="alignedBadge">ALIGNED</span>}
                        <span className="tvLtp">{ltpTag(m.symbol, m.side, m.entry)}</span>
                      </div>
                      <div className="tvMid">
                        <span className={`tvChip ${m.star ? "star" : col.side === "BUY" ? "buy" : "sell"}`}>{m.lines.map(line => <span key={line}>{line}</span>)}</span>
                        <span className="tvNums">
                          <span>Entry <b>{m.entry == null ? "—" : fmt(m.entry)}</b></span>
                          <span>SL <b>{m.stop_loss == null ? "—" : fmt(m.stop_loss)}</b></span>
                          <span>T1 <b>{m.target1 == null ? "—" : fmt(m.target1)}</b></span>
                          <span>T2 <b>{m.target2 == null ? "—" : fmt(m.target2)}</b></span>
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </section>
        );
      })()}

      <section className="pinePanel" aria-label="Rest Then Run watch">
        <div className="pinePanelHead"><strong>REST THEN RUN · watch MOVE (5m)</strong><span>{rtRows.length} signals</span></div>
        <small className="pinePanelHint">Akela RT kamzor hai (backtest: close -0.12%). Sirf confirmation: PX/MM/Brahmos ke saath 3+ scripts ho tab lo · 12:00 ke baad mat lo · stop = day low · TradingView se verify karo</small>
        {rtRows.length === 0 ? (
          <div className="selectorEmpty">No watch MOVE yet today.</div>
        ) : (
          <div className="pineRows">
            {rtItems.map(({ row, repeats, cluster }) => (
              <div key={row.id} className={`pineRow rt-move${isAligned(row.symbol) ? " aligned" : ""}${bv9(row.symbol) ? " brahmosList" : ""}`}>
                <span className="pineTime">{clock(row.bar_time)}</span>
                <strong>{row.symbol}{bv9Badge(row.symbol)}{isAligned(row.symbol) && <span className="alignedBadge">ALIGNED</span>}{repeats > 0 && <span className="rtRepeat">+{repeats} repeat</span>}{cluster && <span className="rtCluster" title="Is candle par 5+ stocks ek saath: market-wide move">MARKET MOVE</span>}</strong>
                <span className="pineKind" title={row.note ?? ""}>{row.note ?? "RT MOVE"}</span>
                <span>Entry <b>{row.entry == null ? "—" : fmt(row.entry)}</b></span>
                <span>SL <b>{row.stop_loss == null ? "—" : fmt(row.stop_loss)}</b></span>
                <span>T1 <b>{row.target1 == null ? "—" : fmt(row.target1)}</b></span>
                <span>T2 <b>{row.target2 == null ? "—" : fmt(row.target2)}</b></span>
                {ltpTag(row.symbol, "BUY", row.entry)}
              </div>
            ))}
          </div>
        )}
      </section>
      </>}
      </>)}

      <details className="detailGroup signalDetails" open><summary>View matching confirmed signals <span>{tableRows.length} rows · score 85+ · sortable table</span></summary>
      <section className="tableWrap">
        <div className="tableHead">
          <div><strong>Confirmed Signals</strong><span>{tableRows.length} rows · score 85 and above · click any column to sort</span></div>
          <div className="legend"><span><i className="legendBuy" /> BUY</span><span><i className="legendSell" /> SELL</span><span>Score / 100</span></div>
        </div>
        <div className="tableScroll">
          <table>
            <thead><tr>{columns.map((col) => (
              <th key={col.key} className={col.align === "right" ? "right" : ""}>
                <button className="sortButton" onClick={() => setSortKey(col.key)}>{col.label}<span>{sortIcon(col.key)}</span></button>
              </th>
            ))}</tr></thead>
            <tbody>
              {loading ? <tr><td colSpan={columns.length} className="empty"><div className="spinner" /><strong>Loading scanner feed…</strong><span>Connecting to live confirmed signals</span></td></tr> :
               tableRows.length === 0 ? <tr><td colSpan={columns.length} className="empty"><strong>No signals with score 85+ match the selected filters</strong><span>Choose another pattern or wait for a qualifying completed 5M confirmation.</span></td></tr> :
               tableRows.map((signal) => {
                 const isBuy = signal.signal_type.toUpperCase().includes("BUY");
                 const score = Number(signal.score ?? 0);
                 return <tr key={signal.id}>
                   <td className="timeCell">{timeFmt(signal.signal_time)}</td>
                   <td className="symbol">{signal.symbol}{articleBadge(signal.symbol, signal.signal_time)}</td>
                   <td className="patternCell">{patternBadge(signal)}</td>
                   <td className="alignmentCell"><strong>{alignmentFor(signal).count}/4 clues</strong><div>{alignmentFor(signal).labels.map(label => <span key={label}>{label}</span>)}</div>{alignmentFor(signal).unavailable.length > 0 && <small title={alignmentFor(signal).unavailable.join(', ')}>Unavailable: {alignmentFor(signal).unavailable.join(', ')}</small>}</td>
                   <td><span className={isBuy ? "signalBadge buyBadge" : "signalBadge sellBadge"}><b>{isBuy ? "BUY" : "SELL"}</b><em>CONFIRMED</em></span></td>
                   <td className="right"><span className={score >= 80 ? "score high" : score >= 65 ? "score mid" : "score low"}>{score}</span></td>
                   <td className="right num">{fmt(signal.ltp)}</td><td className="right num">{fmt(signal.entry)}</td><td className="right num sl">{fmt(signal.stop_loss)}</td>
                   <td className="right num target">{fmt(signal.target1)}</td><td className="right num target">{fmt(signal.target2)}</td>
                   <td className="right num">{fmt(signal.risk_reward)}</td><td className="right num">{fmt(signal.rvol)}×</td><td className="right num">{fmt(signal.breakout_level)}</td>
                   <td><span className="setupBadge">FIRST BREAK</span></td>
                 </tr>;
               })}
            </tbody>
          </table>
        </div>
      </section>
      </details>

      </>}

      {tab === "swing" && <>
      {(sisPanel.picks.length > 0 || sisPanel.swings.length > 0) && (
        <div className="sisAlert" role="status" aria-label="SIS and swing alerts">
          <span className="sisAlertTitle">SIS · SWING ALERT</span>
          {sisPanel.picks.map(it => <span className={`sisChip ${it.late ? "swing weak" : "pick"}`} key={`p${it.symbol}${it.side}`}>{it.late ? "" : "★ "}{it.symbol} <em className={it.side.toLowerCase()}>{it.side}</em> <i>{it.late ? "Late pick, mat lo" : "Pehli pasand"} · {hmClose(it.barTime)}</i>{it.hara && <u>HARA ✓</u>}</span>)}
          {sisPanel.swings.map(it => <span className={`sisChip swing${it.late || !it.sisOk ? " weak" : ""}`} key={`s${it.symbol}${it.side}`}>{it.symbol} <em className={it.side.toLowerCase()}>{it.side}</em> <i>{it.sisOk ? "Swing + SIS" : "Swing"} · {hmClose(it.barTime)}</i>{it.hara && <u>HARA ✓</u>}</span>)}
        </div>
      )}

      <section className="sisWrap sisMain" aria-label="SIS Pehli Pasand">
        <div className="confirmHead"><div><span className="deskKicker">MAIN SIGNAL · PAPER TRADE</span><h2>SIS PEHLI PASAND · 09:30 entry</h2><p>SIS + Swing entry + volume rank 1–20. Backtest April–December 2026: 09:30 entry 100 trades, +0.24R average, 59% jeet. 09:35 ya baad: 41 trades, −0.18R, isliye mat lo.</p></div></div>
        {sisPanel.picks.length ? sisPanel.picks.map(sisRow) : <div className="deskEmpty">Aaj abhi koi pick nahi. Average 2 din me ek aata hai, 09:30 par.</div>}
      </section>

      <section className="sisWrap" aria-label="PAKKA aur Top 3 Vol">
        <div className="sisSubHead">PAKKA AUR TOP 3 VOL <small>sirf paper trade. PT list me na ho tab bhi yahan aata hai. Entry tag wale time ka bhaav hai.</small></div>
        {signalTags.trades.length === 0 ? <div className="tEmpty">Aaj abhi koi nahi. PAKKA 09:20 se 09:45 ke beech aata hai, 9 mahine me 186 me se 68 din aaya. Top 3 Vol 09:25 par.</div> :
          <div className="tTagList">{signalTags.trades.map(t => {
            const now = livePrices[t.symbol]?.ltp ?? null, pct = pnlPct(t.side, t.entry, now);
            const trade = paper.trades.find(x => x.day === todayIso && x.set === t.kind && x.symbol === t.symbol && x.side === t.side);
            const inPt = signals.some(x => x.symbol === t.symbol && x.signal_type === t.side);
            return <div key={t.kind + t.symbol + t.side}>
              <span><strong>{t.symbol}</strong><span className={`sisSide ${t.side.toLowerCase()}`}>{t.side}</span><span className={`tTag solo ${t.kind === "PAKKA" ? "pakka" : "top3"}`}>{t.kind === "PAKKA" ? "PAKKA" : "TOP 3 VOL"} {hmClose(t.at)}</span><small>{t.note}{inPt ? "" : " · PT me nahi"}</small></span>
              <span><small>Entry</small>{fmt(t.entry)}</span><span><small>Abhi</small>{fmt(now)}</span><span><small>SL</small>{fmt(t.stop)}</span><span><small>1R</small>{fmt(t.t1)}</span>
              <span className={pct == null ? "" : pct > 0 ? "tUp" : "tDn"}><small>Faayda</small>{pct == null ? "—" : `${pct > 0 ? "+" : ""}${fmt(pct)}%`}</span>
              <span className={trade?.r == null ? "" : trade.r > 0 ? "tUp" : "tDn"}><small>Paper</small>{trade?.r == null ? "—" : rText(trade.r)}{trade?.state === "open" ? " chalu" : ""}</span>
            </div>;
          })}</div>}
      </section>

      <details className="collapsible sisWeak" open>
        <summary>Baaki Swing aur SIS ({sisPanel.swings.length + sisPanel.nazar.length}) · sirf dekhne ke liye, backtest me fayda nahi</summary>
        <section className="sisWrap" aria-label="Other swing and SIS signals">
          <div className="sisSubHead swing">SWING signals (video wale rules) <small>9:15 mazboot candle · agli chhoti candle · dono kal ke high ke upar · dono ka high toota = entry. 9 mahine ka backtest: SIS ke saath −0.04R (862 trades), bina SIS −0.11R (1,296 trades).</small></div>
          {sisPanel.swings.length ? sisPanel.swings.map(sisRow) : <div className="deskEmpty">Abhi koi aur Swing entry nahi.</div>}
          <div className="sisSubHead nazar">SIRF NAZAR <small>SIS + volume rank 1–20, par Swing entry abhi nahi aayi. Entry nahi, bas dekhte raho.</small></div>
          <div className="sisNazar">{sisPanel.nazar.length ? sisPanel.nazar.map(it => <span className={`sisChip nazar ${it.side.toLowerCase()}`} key={`n${it.symbol}${it.side}`}>{it.symbol} {it.side} · rank {it.rank ?? "—"}{it.vol != null ? ` · ${it.vol.toFixed(1)}x` : ""}</span>) : <span className="deskEmpty">Abhi koi nahi.</span>}</div>
          {sisPanel.others.length > 0 && <div className="deskFoot">{sisPanel.others.length} aur SIS (rank 20 ke baad) chhupaye hain.</div>}
        </section>
      </details>

      </>}

      {tab === "opening" && <>
      <section className="openingDesk" aria-label="One-minute opening leaders and market breadth">
        <div className="openingHead"><div><span className="deskKicker">OPENING ACTIVITY · 09:15 IST</span><h2>Daily movement shortlist</h2><p>Completed 1-minute candle, volume versus the previous session’s first 15 minutes, price action and sector context. Watch candidates only; confirmed signals stay separate.</p></div><span className="openingCount">{openingLeaders.length} selected</span></div>
        <div className="openingContext">
          <div className="breadthCard"><div className="openingContextTitle">MARKET BREADTH <span className={marketBear ? "down" : ""}>{breadth.label}</span></div><div className="breadthNumbers"><b className="up">{breadth.advances}<small>UP</small></b><b>{breadth.unchanged}<small>FLAT</small></b><b className="down">{breadth.declines}<small>DOWN</small></b><b>{breadth.ratio == null ? "—" : fmt(breadth.ratio)}<small>A:D</small></b></div><div className="breadthBar"><i style={{width: breadth.covered ? `${breadth.advances / breadth.covered * 100}%` : "0%"}} /><em style={{width: breadth.covered ? `${breadth.declines / breadth.covered * 100}%` : "0%"}} /></div><small className="openingNote">{breadth.covered}/{breadth.universe || "—"} F&amp;O stocks with today’s quote · partial coverage is marked above</small></div>
          <div className="rotationCard"><div className="openingContextTitle">SECTOR ROTATION <span>{rotatingSectors.length} mapped sectors</span></div>{rotatingSectors.length ? rotatingSectors.slice(0, 5).map((sector, index) => <div className="rotationRow" key={sector.sector}><span>{index + 1}. {sector.sector}</span><b className={sector.change >= 0 ? "up" : "down"}>{sector.change >= 0 ? "+" : ""}{fmt(sector.change)}%</b></div>) : <div className="deskEmpty">Sector quotes are not available yet.</div>}</div>
        </div>
        <div className="openingColumns">{(["EXPLOSIVE", "STRONG", "SPURT"] as const).map(tier => <div className="openingColumn" key={tier}><div className={`openingColumnTitle ${tier.toLowerCase()}`}>{tier}<span>{openingLeaders.filter(row => row.tier === tier).length}</span></div>{openingLeaders.filter(row => row.tier === tier).map(row => <div className="openingItem" key={row.symbol}><div className="openingItemTop"><strong>{row.symbol}</strong><b className={row.direction === "UP WATCH" ? "up" : "down"}>{row.direction === "UP WATCH" ? "↑" : "↓"} {row.score}</b></div><div className="openingItemTags"><span>{row.volumeMultiple.toFixed(1)}× volume</span><span>{row.direction}</span><span>Gap {row.gapPct >= 0 ? "+" : ""}{fmt(row.gapPct)}%</span></div><p>{row.reasons.slice(1).join(" · ")}</p>{row.sectorLabel && <small className="openingSector">{row.sectorLabel}</small>}{haraBadge(row.symbol)}{articleBadge(row.symbol, row.openingCloseAt)}{row.direction === "UP WATCH" && comboBadge(row.symbol)}{row.direction === "UP WATCH" && row.gapPct >= 2 && !row.confirmed && !comboOf(row.symbol) && <small className="openingSector" title="PT PDH close-break pe chalta hai: gap 2% se upar khulne par PT / A+ aane ki umeed kam">gap-up: PT/A+ kam aata hai, yahi list dekho</small>}{row.confirmed && <small className="openingConfirmed">5M {row.direction === "UP WATCH" ? "BUY" : "SELL"} CONFIRMED</small>}</div>)}{openingLeaders.every(row => row.tier !== tier) && <div className="deskEmpty">No qualified stocks in this tier.</div>}</div>)}</div>
        <small className="openingNote openingFooter">Minimum: 3× relative opening volume, 35% candle body, directional close near the candle edge and 0.5% move from previous close. Gap-led exception: ≥2% same-direction gap, ≥10× volume, ≥30% body and ≥65% directional close. Scores rank observed setups, not future returns. Volume alone cannot identify institutional buying.</small>
      </section>

      </>}

      {tab === "news" && <>
      <details className="collapsible" open>
      <summary>Article watch (Buying &amp; selling)</summary>
      <section className="filingsPanel" aria-label="Daily article stock movement outlook">
        <div className="filingsHead"><div><span className="deskKicker">TODAY’S ARTICLE STOCKS · MONEYCONTROL + UPSTOX</span><h2>Buying &amp; selling watch</h2><p>All article stocks in the F&amp;O scanner universe are checked against pre-market, opening volume and price, sector, and timely news/OI. Only the scanner’s 5-minute rule confirms a signal.</p></div><span className="filingsCount">{articleOutlooks.length} stocks assessed</span></div>
        {articleOutlooks.length ? <><div className="outlookGrid">{(["BUY", "SELL"] as const).map(direction => {
          const rows = articleOutlooks.filter(row => row.direction === direction);
          return <div className="outlookColumn" key={direction}><div className={`outlookTitle ${direction === "BUY" ? "up" : "down"}`}>{direction === "BUY" ? "POSSIBLE BUYING" : "POSSIBLE SELLING"}<span>{rows.length}</span></div>
            {rows.length ? rows.map(row => <div className="outlookRow" key={row.symbol}>
              <div className="outlookName"><strong>{row.symbol}</strong><span className={row.confirmed ? "outlookConfirmed" : "outlookWatch"}>{row.confirmed ? `${direction} 5M BREAK` : "WATCH ONLY"}</span><b>{row.score}/4 clues</b></div>
              <div className="outlookClues">{row.clues.map(clue => <span key={clue}>{clue}</span>)}</div>
              <small className="outlookMeta">{row.sources.join(" + ")} · Missing: {row.missing.join(", ") || "none"}{row.articles[0] && <a href={row.articles[0].url} target="_blank" rel="noreferrer" title={row.articles[0].title}>Source ↗</a>}</small>
            </div>) : <div className="deskEmpty">No article stock has enough {direction === "BUY" ? "buying" : "selling"} evidence yet.</div>}
          </div>;
        })}</div><div className="outlookColumn outlookPending"><div className="outlookTitle">NEEDS CONFIRMATION <span>{articleAwaiting}</span></div>
          {articleOutlooks.filter(row => !row.direction).map(row => <div className="outlookRow" key={row.symbol}>
            <div className="outlookName"><strong>{row.symbol}</strong><span className="outlookWatch">{row.lean ? `${row.lean} TILT · NOT CONFIRMED` : "NO CLEAR DIRECTION"}</span><b>{row.score}/4 clues</b></div>
            {row.clues.length > 0 && <div className="outlookClues">{row.clues.map(clue => <span key={clue}>{clue}</span>)}</div>}
            <small className="outlookMeta">{row.sources.join(" + ")} · Missing: {row.missing.join(", ") || "none"}{row.articles[0] && <a href={row.articles[0].url} target="_blank" rel="noreferrer" title={row.articles[0].title}>Source ↗</a>}</small>
          </div>)}
          {!articleAwaiting && <div className="deskEmpty">Every assessed article stock has a directional watch or a confirmed signal.</div>}
        </div><p className="outlookFoot">All {articleOutlooks.length} matched article stocks are shown. A tilt needs more evidence before it becomes a directional watch; the four clues are not a probability or a trade recommendation.</p></>
          : <div className="filingsEmpty">No same-day Moneycontrol or Upstox article has matched the scanner universe yet. The worker checks publisher pages every 15 minutes.</div>}
      </section>
      </details>

      <section className="desk" aria-label="Scanner decision overview">
        <div className="deskHead"><div><span className="deskKicker">TODAY AT A GLANCE</span><h2>Movement watch & confirmations</h2><p>Pre-market rows are watch candidates. Only a completed 5-minute break is a confirmed signal.</p></div><div className={health.status === "LIVE" ? "statusChip live" : "statusChip"}>{health.status === "LIVE" ? "● LIVE WORKER" : "● WORKER " + health.status}<small>Heartbeat {timeFmt(health.last_run_at)} IST</small></div></div>
        <div className="deskGrid">
          <div className="deskPanel"><div className="deskPanelTitle">PRE-MARKET WATCH <span>{preMarketRows.length} selected</span></div>{preMarketRows.length ? rankedPreMarketRows.slice(0, 4).map(row => <div className="deskItem" key={row.id}><div><b>{row.symbol}</b>{sectorBadge(row.symbol, row.movement_direction)}{articleBadge(row.symbol, row.snapshot_time)}<small>{row.movement_direction} · {row.aligned_snapshots}/{row.observed_snapshots} aligned snapshots</small></div><strong>{fmt(row.indicative_gap_pct)}%</strong></div>) : <div className="deskEmpty">No qualified watch candidates for this session.</div>}<div className="deskFoot">NSE snapshot {timeFmt(preMarketSnapshotTime)} IST · {preMarketSnapshotCount}/9 captured{preMarketSnapshotCount > 0 && !preMarketStudyComplete ? " · incomplete" : ""} · indicative only</div></div>
          <div className="deskPanel"><div className="deskPanelTitle">ALIGNED CONFIRMATIONS <span>{preMarketConfirmedRows.length} matched</span></div>{preMarketConfirmedRows.length ? preMarketConfirmedRows.slice(0, 4).map(({signal,premarket}) => <div className="deskItem" key={signal.id}><div><b>{signal.symbol} <em className={signal.signal_type === "BUY" ? "up" : "down"}>{signal.signal_type}</em></b>{sectorBadge(signal.symbol, signal.signal_type)}{patternBadge(signal)}{articleBadge(signal.symbol, signal.signal_time)}<small>{signalClock(signal)} · pre-open {premarket.movement_direction}</small></div><strong>{fmt(signal.score,0)}</strong></div>) : <div className="deskEmpty">No pre-market candidate has an aligned confirmed signal yet.</div>}<div className="deskFoot">Agreement is context; it does not change the signal rule.</div></div>
        </div>
      </section>

      <details className="detailGroup"><summary>Explore detailed studies <span>Hot stocks · technical watch · pre-market · cross-section</span></summary>
      <section className="watchlistWrap hotStocksWrap">
        <div className="watchlistHead">
          <div>
            <strong>TODAY'S HOT STOCKS</strong>
            <span>
              {hotStocks.length
                ? `Pre-open scan · completed ${hotStocks[0].trade_date} session + fresh Moneycontrol news · movement watchlist only · no BUY/SELL direction`
                : "Pre-open movement scanner · previous completed session + Moneycontrol catalysts · no BUY/SELL direction"}
            </span>
          </div>
          <div className="watchlistBadge">{hotStocks.length} candidates</div>
        </div>
        <div className="hotSingle">
          {hotStocks.length === 0 ? <div className="watchEmpty">No qualified news-backed candidates available. Check the worker's morning scan status.</div> :
            hotStocks.slice(0, 5).map((row, index) => (
              <div className="hotRow" key={row.id}>
                <div className="watchRank">{index + 1}</div>
                <div className="watchSymbol"><strong>{row.symbol}</strong><small>{row.company_name ?? row.symbol}</small></div>
                <div className="hotMetrics">
                  {row.change_percent != null && <span>D-1 {fmt(row.change_percent)}%</span>}
                  {row.volume_multiple != null && <span>Vol {fmt(row.volume_multiple)}×</span>}
                  <span>Tech {row.technical_score}</span>
                  <span>News {row.news_score}</span>
                  {row.news_impact && row.news_impact !== "NO MATERIAL NEWS" && <span>{row.news_impact}</span>}
                  {row.reasons.slice(0, 2).map((reason) => <span key={reason}>{reason}</span>)}
                </div>
                <div className="hotNews" title={row.news_summary ?? ""}>
                  <span>{row.news_summary ? row.news_summary : "No eligible fresh stock-specific headline"}</span>
                  {(row.news_source || row.published_ist) && <small>{row.news_source ?? "News source"}{row.published_ist ? " · " + new Date(row.published_ist).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: true }) + " IST" : ""}</small>}
                </div>
                <div className="watchScore">{row.score}</div>
              </div>
            ))}
        </div>
      </section>

      <section className="watchlistWrap hotStocksWrap">
        <div className="watchlistHead">
          <div>
            <strong>TECHNICAL-ONLY WATCH</strong>
            <span>Technical score ≥ 55 · no eligible fresh, timestamp-verified stock-specific news · watchlist only, not a BUY/SELL signal</span>
          </div>
          <div className="watchlistBadge">{technicalOnlyRows.length} candidates</div>
        </div>
        <div className="hotSingle">
          {technicalOnlyRows.length === 0 ? <div className="watchEmpty">No technical-only candidates for the latest completed session.</div> :
            technicalOnlyRows.slice(0, 5).map((row, index) => (
              <div className="hotRow" key={row.id ?? row.symbol}>
                <div className="watchRank">{index + 1}</div>
                <div className="watchSymbol"><strong>{row.symbol}</strong><small>{row.company_name ?? row.symbol}</small></div>
                <div className="hotMetrics">
                  {row.change_percent != null && <span>D-1 {fmt(row.change_percent)}%</span>}
                  {row.volume_multiple != null && <span>Vol {fmt(row.volume_multiple)}×</span>}
                  <span>Tech {row.technical_score}</span>
                  <span>News {row.news_score}</span>
                  {row.reasons.slice(0, 2).map((reason) => <span key={reason}>{reason}</span>)}
                </div>
                <div className="hotNews" title={row.news_summary ?? ""}>{row.news_summary ?? "No eligible fresh stock-specific headline"}</div>
                <div className="watchScore">{row.score}</div>
              </div>
            ))}
        </div>
      </section>

      <section className="watchlistWrap hotStocksWrap">
        <div className="watchlistHead">
          <div>
            <strong>PRE-MARKET MOVEMENT WATCH · 09:00–09:08 IST</strong>
            <span>
              {preMarketSnapshotTime
                ? `${preMarketRows.length} selected from ${preMarketSourceCount} NSE symbols · ${preMarketSnapshotCount}/9 snapshots ${preMarketStudyComplete ? "captured" : "captured; incomplete study"}${preMarketWindowStart && preMarketWindowEnd ? ` · ${timeFmt(preMarketWindowStart)}–${timeFmt(preMarketWindowEnd)} IST` : ""} · latest ${timeFmt(preMarketSnapshotTime)} IST · price gap + order pressure + repeated snapshots`
                : "Waiting for the next 09:00–09:08 IST snapshot · NSE indicative data only, not a BUY/SELL signal"}
            </span>
          </div>
          <div className="watchlistBadge">{preMarketRows.length} candidates</div>
        </div>
        {preMarketRows.length === 0 ? <div className="watchEmpty">No stock meets the movement watch criteria yet. The study needs at least 3 snapshots, a meaningful indicative gap and liquid, consistent order pressure.</div> :
          <div className="tableScroll" style={{maxHeight: 360}}>
            <table style={{minWidth: 1050}}>
              <thead><tr><th>SYMBOL</th><th>DIRECTION</th><th className="right">WATCH SCORE</th><th className="right">CONSISTENCY</th><th className="right">PREV CLOSE</th><th className="right">INDICATIVE GAP</th><th className="right">IEP</th><th className="right">TRADE QTY</th><th className="right">BUY QTY</th><th className="right">SELL QTY</th><th className="right">IMBALANCE</th><th className="right">OI CHANGE %</th><th>FRESH NEWS, IF AVAILABLE</th></tr></thead>
              <tbody>{rankedPreMarketRows.map((row) => (
                <tr key={row.id}>
                  <td className="symbol">{row.symbol}{sectorBadge(row.symbol, row.movement_direction)}{articleBadge(row.symbol, row.snapshot_time)}</td>
                  <td><span className="setupBadge">{row.movement_direction}</span></td>
                  <td className="right num">{row.movement_score}</td>
                  <td className="right num">{row.aligned_snapshots}/3 · {row.observed_snapshots} total</td>
                  <td className="right num">{fmt(row.previous_close)}</td>
                  <td className="right num">{row.indicative_gap_pct == null ? "—" : fmt(row.indicative_gap_pct) + "%"}</td>
                  <td className="right num">{fmt(row.indicative_price)}</td>
                  <td className="right num">{row.indicative_tradable_qty == null ? "—" : Math.round(row.indicative_tradable_qty).toLocaleString("en-IN")}</td>
                  <td className="right num">{row.buy_qty == null ? "—" : Math.round(row.buy_qty).toLocaleString("en-IN")}</td>
                  <td className="right num">{row.sell_qty == null ? "—" : Math.round(row.sell_qty).toLocaleString("en-IN")}</td>
                  <td className="right num">{row.imbalance_qty == null ? "—" : Math.round(row.imbalance_qty).toLocaleString("en-IN")}</td>
                  <td className="right num">{row.oi_change_pct == null ? "—" : fmt(row.oi_change_pct) + "%"}</td>
                  <td>{newsBySymbol.get(row.symbol)?.news_summary ?? "—"}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>}
        <div className="watchlistHead">
          <span>Sources: <a href="https://www.nseindia.com/market-data/pre-open-market-cm-and-emerge-market" target="_blank" rel="noreferrer">NSE Pre-Open Market</a> · <a href="https://www.nseindia.com/market-data/oi-spurts" target="_blank" rel="noreferrer">NSE OI Spurts</a>. Watch score ranks the observed setup; it is not a probability. News appears only when today's timestamp-verified headline is available.</span>
        </div>
      </section>

      <section className="watchlistWrap hotStocksWrap">
        <div className="watchlistHead">
          <div>
            <strong>PRE-MARKET WATCH × ALIGNED CONFIRMED SIGNALS</strong>
            <span>Movement watch candidates whose pre-market direction agrees with a confirmed BUY or SELL signal. This comparison does not create signals.</span>
          </div>
          <div className="watchlistBadge">{preMarketConfirmedRows.length} aligned</div>
        </div>
        {preMarketConfirmedRows.length === 0 ? <div className="watchEmpty">No movement watch candidate has a confirmed signal in the same direction yet.</div> :
          <div className="tableScroll" style={{maxHeight: 320}}>
            <table style={{minWidth: 1050}}>
              <thead><tr><th>SYMBOL</th><th>SIGNAL</th><th className="right">SIGNAL SCORE</th><th>SIGNAL TIME</th><th>PRE-MARKET BIAS</th><th className="right">INDICATIVE GAP</th><th className="right">OI CHANGE</th><th>PRE-MARKET CONTEXT</th></tr></thead>
              <tbody>{preMarketConfirmedRows.map(({signal, premarket}) => (
                <tr key={signal.id}>
                  <td className="symbol">{signal.symbol}{sectorBadge(signal.symbol, signal.signal_type)}{patternBadge(signal)}{articleBadge(signal.symbol, signal.signal_time)}</td>
                  <td><span className="setupBadge">{signal.signal_type}</span></td>
                  <td className="right num">{fmt(signal.score)}</td>
                  <td>{signalClock(signal)}</td>
                  <td><span className="setupBadge">{premarket.preopen_bias || "NEUTRAL / MIXED"}</span></td>
                  <td className="right num">{premarket.indicative_gap_pct == null ? "—" : fmt(premarket.indicative_gap_pct) + "%"}</td>
                  <td className="right num">{premarket.oi_change_pct == null ? "—" : fmt(premarket.oi_change_pct) + "%"}</td>
                  <td>{(premarket.reasons ?? []).join(" · ") || "NSE source match"}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>}
      </section>

      <section className="watchlistWrap hotStocksWrap">
        <div className="watchlistHead">
          <div>
            <strong>COMMON STOCKS · CROSS-SECTION MATCH</strong>
            <span>Confirmed signal + at least one other displayed section. Each distinct heading is counted once; more matches rank first.</span>
          </div>
          <div className="watchlistBadge">{commonStockRows.length} common</div>
        </div>
        {commonStockRows.length === 0 ? <div className="watchEmpty">No confirmed stock appears in another section yet.</div> :
          <div className="tableScroll" style={{maxHeight: 300}}>
            <table style={{minWidth: 850}}>
              <thead><tr><th>SYMBOL</th><th className="right">MATCHING HEADINGS</th><th>SECTIONS</th><th>STATUS</th></tr></thead>
              <tbody>{commonStockRows.map(row => (
                <tr key={row.symbol}>
                  <td className="symbol">{row.symbol}</td>
                  <td className="right num">{row.count}</td>
                  <td style={{whiteSpace:"normal",minWidth:350}}>{row.sections.join(" · ")}</td>
                  <td><span className="setupBadge">CONFIRMED + OTHER SECTION</span></td>
                </tr>
              ))}</tbody>
            </table>
          </div>}
      </section>

      </details>

      </>}

      {tab === "paper" && <>
      <section className="sisWrap" aria-label="Paper trades">
        <div className="sisSubHead">PAPER TRADE KA HISAAB <small>30 Dec 2026 se, 0.06% kharcha kaat kar. 1R = entry se SL ki doori. SIS me sirf 09:30 entry ginte hain.</small></div>
        <div className="paperTable" role="table" aria-label="Paper trade summary">
          <div className="paperHead" role="row"><span>Signal</span><span>Trades</span><span>Jeet</span><span>Average</span><span>Total</span><span>Backtest average</span></div>
          {([
            ["SIS Pehli Pasand", paper, "+0.24R (100)", "main"],
            ["↳ HARA ✓", paper.withHara, "+0.26R (75)", "sub"],
            ["↳ HARA ✗", paper.noHara, "+0.16R (25)", "sub"],
            ["Top BUY", paper.topBuy, "−0.06R (182)", ""],
            ["Top SELL", paper.topSell, "−0.03R (178)", ""],
            ["PAKKA", paper.pakka, "+0.23R (93)", "goal"],
            ["Top 3 Vol SELL", paper.top3, "+0.08R (173)", "goal"],
          ] as const).map(([name, x, past, cls]) => <div className={`paperSum ${cls}`} role="row" key={name}>
            <strong>{name}</strong><span>{x.count}{cls === "main" || cls === "goal" ? " / 30" : ""}</span><span>{x.count ? `${Math.round(x.wins / x.count * 100)}%` : "—"}</span>
            <b className={x.avg == null ? "" : x.avg > 0 ? "pos" : "neg"}>{x.avg == null ? "—" : rText(x.avg)}</b><b className={!x.count ? "" : x.total > 0 ? "pos" : "neg"}>{x.count ? rText(x.total) : "—"}</b><span>{past}</span>
          </div>)}
        </div>
        {paper.trades.length > 0 && <div className="paperList">
          {paper.trades.map(t => <div className={`paperRow${t.late || t.oldRule || t.state === "skipped" ? " weak" : ""}`} key={t.key}>
            <span>{t.day.split("-").reverse().join("-")}</span><span>{t.set === "SIS" ? "SIS" : t.set === "TOP BUY" ? "Top BUY" : t.set === "TOP SELL" ? "Top SELL" : t.set === "PAKKA" ? "PAKKA" : "Top 3 Vol"}</span><strong>{t.symbol}{t.hara != null && <i className={t.hara ? "pos" : ""}>{t.hara ? "HARA ✓" : "HARA ✗"}</i>}</strong><span className={`sisSide ${t.side.toLowerCase()}`}>{t.side}</span>
            <span>{hmClose(t.barTime)}</span><span>Entry {fmt(t.entry)}</span><span>SL {fmt(t.stop)}</span>
            <b className={t.r == null ? "" : t.r > 0 ? "pos" : "neg"}>{t.r == null ? "—" : rText(t.r)}</b>
            <span>{t.late ? "Late, gina nahi" : t.oldRule ? "Purana rule, gina nahi" : t.state === "closed" ? (t.half ? "Poora · T1 ✓" : "Poora") : t.state === "open" ? "Chal raha / adhoora" : t.state === "skipped" ? "Entry nahi bani" : "Result baaki"}</span>
          </div>)}
        </div>}
        <div className="deskFoot">Top BUY / Top SELL: stock 09:35 (BUY) aur 09:25 (SELL) par fix hota hai. Entry signal ke bhaav par: A+ me jis candle par PT, PX aur Morning teeno aa jayein, SELL me PT signal ki candle. SL card wala. Exit: T1 par aadhi quantity band, baaki aadhi ka SL cost par, aur 15:15 par exit. Signal pakka hone se pehle SL ya T1 lag chuka ho to trade nahi. 1 January 2027 se pehle ke Top trades purane rule ke hain (entry 09:35 / 09:25), isliye gine nahi jaate. <br />SIS exit: shuru me SL wahi jo Swing ne diya, 1R par SL cost par, phir best bhaav se 1R peeche trail, 15:15 par band. Result app khud likhta hai, isliye app 15:20 tak khula rakhein. April–September me ye average sirf +0.14R tha aur 3 sabse bade winners par tika tha, isliye pehle 30 paper trade. SL se zyada loss gap ya tezi me ho sakta hai. <br />PAKKA aur Top 3 Vol: entry tag wali candle ke close par, SL 0.6% se 2.5% ke beech, exit SIS jaisa. Inme slippage bhi kati hai (entry 0.02%, SL 0.05%). PAKKA isi saal ke data se bana hai, isliye asli nateeja kam ho sakta hai.</div>
      </section>

      <details className="collapsible" open>
      <summary>Measured outcomes (30 days)</summary>
      <section className="evidence" aria-label="Measured scanner outcomes"><div><span className="deskKicker">MEASURED OUTCOMES · LAST 30 DAYS</span><h2>Signal evidence</h2><p>Forward returns use completed 1-minute candles after confirmation. Scores rank setups, not win probabilities.</p></div>{performance ? <div className="evidenceStats"><div><b>{performance.complete}</b><span>complete / {performance.tracked} tracked</span></div><div><b>{performance.firstHit.target} / {performance.firstHit.stop}</b><span>target first / stop first</span></div><div><b>{performance.medianReturnPct["60"] == null ? "—" : `${performance.medianReturnPct["60"]}%`}</b><span>median 60-min directional return</span></div><div><b>{performance.firstHit.ambiguous}</b><span>ambiguous OHLC bars</span></div></div> : <div className="deskEmpty">Outcome history is not available yet.</div>}{performance && <div className="scoreBands"><b>Score bands · 60-min median</b>{performance.scoreBands.map(band => <span key={band.label}>{band.label}: {band.sample} signals · {band.medianReturn60Pct == null ? "—" : `${band.medianReturn60Pct}%`}</span>)}</div>}<small className="evidenceNote">{performance && !performance.sufficientSample ? "Small sample: wait for at least 30 completed, prospectively measured signals before judging accuracy." : "Historical rows without prospective candle tracking are excluded."}</small></section>
      </details>

      </>}

      <footer><span>Prime Scanner · NSE F&O universe · 5-minute engine</span><span>{lastRefresh ? "Updated " + lastRefresh.toLocaleTimeString("en-IN") : "Connecting…"}</span></footer>

      <style jsx>{`
        .patternFilter { display:flex; flex-direction:column; gap:5px; color:#9bb1cd; font-size:11px; font-weight:700; }
        .patternFilter select { background:#0d1d30; color:#d5e8ff; border:1px solid #34506d; border-radius:8px; padding:9px 12px; min-width:215px; font-size:12px; }
        .filterExplanation { max-width:1680px; margin:0 auto 14px; color:#95aec9; font-size:11px; line-height:1.6; }
        .contextGrid { display:grid; grid-template-columns:repeat(auto-fit,minmax(280px,1fr)); gap:12px; padding:16px; max-height:620px; overflow:auto; }
        .contextCard { padding:15px; background:#0b1626; border:1px solid #29415d; border-radius:12px; margin-bottom:12px; min-width:0; }
        .contextTitle { display:flex; justify-content:space-between; gap:12px; align-items:center; margin-bottom:8px; }
        .contextTitle strong { font-size:15px; color:#e6efff; } .contextTitle span { color:#82d7c0; font-size:11px; }
        .contextCard p { font-size:11px; color:#a6b8d1; line-height:1.6; margin:8px 0; } .contextCard small { font-size:11px; color:#8eabc5; }
        .contextTags { display:flex; gap:6px; flex-wrap:wrap; margin-top:10px; } .contextTags b,.contextTags>span { border:1px solid #2c4763; background:#12263a; padding:5px 7px; border-radius:5px; color:#b9d7ed; font-size:11px; }
        .patternCell { min-width:230px; max-width:320px; white-space:normal; }
        .patternCell :global(small) { display:block; margin:4px 0; font-size:11px; line-height:1.5; }
        :global(.sectorSupport) { display:block; font-size:11px; margin-top:5px; color:#8da0b9; } :global(.sectorSupport.supported) { color:#f5ce79; font-weight:800; padding:4px 7px; border:1px solid #6a562c; border-radius:5px; background:#302719; width:fit-content; }
        .contextNews a { display:block; margin:8px 0; font-size:11px; line-height:1.5; color:#88c9f5; } .contextNews small { display:block; }
        @media(max-width:700px) { .contextGrid {grid-template-columns:1fr;} }
        .openingDesk { max-width:1680px; margin:0 auto 14px; padding:18px; border:1px solid #2b4659; border-radius:16px; background:linear-gradient(135deg,#102c35,#0c1726 48%,#101c2b); }
        .openingHead { display:flex; justify-content:space-between; align-items:flex-start; gap:16px; margin-bottom:15px; }
        .openingHead h2 { margin:5px 0; font-size:21px; letter-spacing:-.5px; }
        .openingHead p { margin:0; color:#9db3c7; font-size:12px; line-height:1.5; }
        .openingCount { flex:none; padding:7px 11px; border:1px solid #397569; border-radius:20px; color:#70dfbd; font-size:11px; font-weight:800; }
        .openingContext { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-bottom:13px; }
        .breadthCard,.rotationCard,.openingColumn { background:#0a1623; border:1px solid #274055; border-radius:11px; overflow:hidden; }
        .breadthCard,.rotationCard { padding:12px 14px; }
        .openingContextTitle { display:flex; justify-content:space-between; gap:8px; color:#dce9f4; font-size:11px; font-weight:800; letter-spacing:.5px; }
        .openingContextTitle span { color:#80cbb8; font-size:11px; letter-spacing:0; }
        .breadthNumbers { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin:13px 0; }
        .breadthNumbers b { font-size:20px; } .breadthNumbers small { display:block; color:#8fa7b8; font-size:11px; font-weight:600; }
        .openingDesk .up { color:#55d9a6; } .openingDesk .down { color:#ff7e93; }
        .breadthBar { display:flex; justify-content:space-between; height:7px; border-radius:8px; background:#324257; overflow:hidden; }
        .breadthBar i { background:#2dc58f; } .breadthBar em { background:#ed677c; }
        .openingNote { display:block; margin-top:9px; color:#829aaf; font-size:11px; line-height:1.5; }
        .rotationRow { display:flex; justify-content:space-between; gap:12px; padding:5px 0; border-bottom:1px solid #1f3345; color:#bfcfe1; font-size:11px; }
        .rotationRow:first-of-type { margin-top:8px; } .rotationRow b { white-space:nowrap; }
        .openingColumns { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:12px; }
        .openingColumnTitle { display:flex; justify-content:space-between; padding:11px 13px; font-size:12px; font-weight:900; letter-spacing:.8px; }
        .openingColumnTitle.explosive { background:#124d3d; color:#9bffcf; } .openingColumnTitle.strong { background:#224675; color:#b6d5ff; } .openingColumnTitle.spurt { background:#65431b; color:#ffe1a5; }
        .openingColumnTitle span { opacity:.8; }
        .openingItem { padding:12px 13px; border-top:1px solid #203549; }
        .openingItemTop { display:flex; justify-content:space-between; align-items:center; gap:10px; }
        .openingItemTop strong { font-size:13px; color:#f1f7ff; } .openingItemTop b { font-size:13px; }
        .openingItemTags { display:flex; flex-wrap:wrap; gap:5px; margin-top:7px; }
        .openingItemTags span,.openingSector,.openingConfirmed { display:inline-block; padding:4px 6px; border:1px solid #345167; border-radius:5px; color:#a9c1d5; font-size:11px; }
        .openingItem p { margin:8px 0 0; color:#8fa8bd; font-size:11px; }
        .openingSector { margin:7px 5px 0 0; border-color:#497b60; color:#8fe4ae; }
        .openingConfirmed { margin:7px 0 0; border-color:#496993; color:#a9ccff; }
        .openingFooter { margin-top:13px; }
        .filingsPanel { max-width:1680px; margin:14px auto; padding:18px; border:1px solid #31506a; border-radius:16px; background:linear-gradient(135deg,#10253a,#0b1728 65%); }
        .filingsHead { display:flex; justify-content:space-between; align-items:center; gap:14px; margin-bottom:14px; }
        .filingsHead h2 { margin:4px 0; font-size:19px; }
        .filingsHead p { margin:0; color:#91a9c2; font-size:11px; }
        .filingsCount { padding:7px 11px; border:1px solid #3a607b; border-radius:18px; color:#b5d9ef; font-size:11px; font-weight:800; white-space:nowrap; }
        .outlookGrid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; }
        .outlookPending { margin-top:12px; }
        .outlookPending .outlookRow { display:inline-block; width:50%; vertical-align:top; box-sizing:border-box; }
        .outlookPending .outlookRow:nth-child(odd) { border-right:1px solid #1d3043; }
        .outlookColumn { min-width:0; border:1px solid #28445d; border-radius:11px; background:#0a1623; overflow:hidden; }
        .outlookTitle { display:flex; justify-content:space-between; padding:11px 13px; border-bottom:1px solid #28445d; background:#102034; font-size:11px; font-weight:900; letter-spacing:.5px; }
        .outlookRow { padding:10px 13px; border-bottom:1px solid #1d3043; }
        .outlookRow:last-child { border-bottom:0; }
        .outlookName { display:flex; flex-wrap:wrap; align-items:center; gap:9px; }
        .outlookName strong { margin-right:auto; color:#e6f2ff; font-size:13px; }
        .outlookName b { color:#a9c9df; font-size:11px; font-variant-numeric:tabular-nums; }
        .outlookConfirmed,.outlookWatch { padding:3px 6px; border-radius:5px; font-size:11px; font-weight:900; letter-spacing:.3px; }
        .outlookConfirmed { border:1px solid #478e74; color:#65e3b1; background:#12362b; }
        .outlookWatch { border:1px solid #49647e; color:#a7c3dd; background:#15283b; }
        .outlookClues { display:flex; flex-wrap:wrap; gap:5px; margin:7px 0 5px; }
        .outlookClues span { padding:3px 6px; border:1px solid #37625f; border-radius:5px; color:#9de0c5; font-size:11px; }
        .outlookMeta { display:block; color:#8199af; font-size:11px; line-height:1.4; }
        .outlookMeta a { float:right; margin-left:8px; color:#89c9ef; text-decoration:none; }
        .outlookMeta a:hover { text-decoration:underline; }
        .outlookFoot { margin:10px 0 0; color:#91a9c2; font-size:11px; }
        .filingsEmpty { padding:18px; border:1px dashed #304963; border-radius:10px; color:#91a9c2; font-size:12px; }
        .filingTag { display:inline-flex; align-items:center; margin:5px 5px 0 0; padding:4px 7px; border:1px solid #7b6631; border-radius:6px; background:#3d3217; color:#ffdb78 !important; font-size:11px !important; font-weight:900 !important; letter-spacing:.35px; line-height:1.25; text-decoration:none; white-space:nowrap; }
        .filingTag:hover { border-color:#ffd36b; background:#59471b; color:#fff0bf !important; }
        .desk,.evidence,.detailGroup { max-width:1680px; margin:0 auto 14px; border:1px solid #24364d; border-radius:16px; background:#0c1624; overflow:hidden; }
        .desk { padding:18px; background:linear-gradient(140deg,#10213a,#0b1523 50%,#10192a); }
        .deskHead { display:flex; justify-content:space-between; gap:18px; align-items:flex-start; margin-bottom:16px; }
        .deskKicker { color:#5dd4b0; font-size:11px; font-weight:800; letter-spacing:1.5px; }
        .desk h2,.evidence h2 { margin:5px 0; font-size:21px; letter-spacing:-.5px; }
        .desk p,.evidence p { margin:0; color:#9baec8; font-size:12px; line-height:1.5; }
        .statusChip { border:1px solid #765c2e; background:#302719; color:#f0bd65; border-radius:9px; padding:10px 12px; font-size:11px; font-weight:800; white-space:nowrap; }
        .statusChip.live { border-color:#22644d; background:#0e2b23; color:#5de1aa; }
        .statusChip small { display:block; margin-top:3px; color:#a8b7ca; font-size:11px; font-weight:500; }
        .deskGrid { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
        .deskPanel { border:1px solid #253952; border-radius:11px; background:#0a1320; overflow:hidden; }
        .deskPanelTitle { display:flex; justify-content:space-between; padding:11px 13px; background:#142238; color:#dce8f7; font-size:11px; font-weight:800; letter-spacing:.5px; }
        .deskPanelTitle span { color:#91a6c1; font-weight:600; letter-spacing:0; }
        .deskItem { display:flex; align-items:center; justify-content:space-between; gap:10px; padding:10px 13px; border-top:1px solid #1b2c42; }
        .deskItem b { color:#f0f5fb; font-size:13px; } .deskItem small { display:block; margin-top:3px; color:#97a9be; font-size:11px; } .deskItem strong { color:#d9e9fb; font-size:13px; }
        .deskItem em { font-size:11px; font-style:normal; margin-left:5px; } .deskItem em.up { color:#54dbaa; } .deskItem em.down { color:#ff8292; }
        .deskFoot { padding:10px 13px; color:#8396af; font-size:11px; border-top:1px solid #1b2c42; }
        .deskEmpty { padding:18px 13px; color:#93a5bc; font-size:12px; }
        .evidence { display:flex; align-items:center; flex-wrap:wrap; justify-content:space-between; gap:14px; padding:17px 18px; }
        .evidenceStats { display:grid; grid-template-columns:repeat(4,minmax(105px,1fr)); gap:8px; }
        .evidenceStats div { padding:9px 10px; border:1px solid #263b54; border-radius:9px; background:#111e30; }
        .evidenceStats b { display:block; color:#e9f3ff; font-size:17px; } .evidenceStats span { display:block; color:#95a9c2; font-size:11px; }
        .scoreBands { display:flex; flex-wrap:wrap; gap:8px; flex-basis:100%; align-items:center; color:#9aafc8; font-size:11px; } .scoreBands b { color:#dce9f8; } .scoreBands span { border:1px solid #2a4059; border-radius:6px; padding:5px 7px; }
        .evidenceNote { flex-basis:100%; color:#8ea0b7; font-size:11px; }
        .detailGroup { border-color:#263952; } .detailGroup summary { display:flex; align-items:center; justify-content:space-between; gap:12px; cursor:pointer; padding:15px 18px; color:#e7f1fc; font-size:13px; font-weight:800; list-style:none; }
        .detailGroup summary::-webkit-details-marker { display:none; } .detailGroup summary::after { content:"＋"; color:#83a5cf; } .detailGroup[open] summary::after { content:"−"; }
        .detailGroup summary span { margin-left:auto; color:#8ba0b9; font-size:11px; font-weight:500; }
        .detailGroup .watchlistWrap,.detailGroup .tableWrap { margin:10px; max-width:none; }
        * { box-sizing: border-box; }
        .page { min-height:100vh; padding:26px 28px 18px; background:radial-gradient(circle at 50% -20%,#12203a 0,#080d16 38%,#060a11 100%); color:#e8edf5; font-family:Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }
        .header,.cards,.toolbar,.tableWrap,footer,.error { max-width:1680px; margin-left:auto; margin-right:auto; }
        .header { display:flex; align-items:center; justify-content:space-between; gap:24px; margin-bottom:22px; }
        .brandRow { display:flex; align-items:center; gap:12px; }
        .logoMark { width:38px; height:38px; border-radius:10px; display:grid; place-items:center; background:linear-gradient(135deg,#1d7cff,#35d49a); color:white; font-weight:900; box-shadow:0 8px 24px rgba(29,124,255,.25); }
        .eyebrow { color:#7e8da5; font-size:11px; letter-spacing:2.2px; font-weight:800; }
        h1 { margin:2px 0 2px; font-size:30px; letter-spacing:-1.1px; line-height:1.1; }
        p { margin:9px 0 0 50px; color:#7e8da5; font-size:12px; }
        .headerRight { display:flex; align-items:center; gap:12px; }
        .marketBadge,.modePill { display:flex; align-items:center; gap:7px; border:1px solid #223149; background:rgba(13,21,34,.82); border-radius:999px; padding:9px 12px; color:#aebbd0; font-size:11px; font-weight:800; letter-spacing:.5px; }
        .pulse,.greenDot { width:7px; height:7px; border-radius:50%; background:#28d486; box-shadow:0 0 12px rgba(40,212,134,.8); }
        .refreshText { color:#64748a; font-size:11px; } .refreshText b { color:#a9b6c9; }
        .cards { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin-bottom:18px; }
        .card { position:relative; overflow:hidden; background:linear-gradient(180deg,rgba(16,26,42,.96),rgba(10,17,28,.96)); border:1px solid #1d2a3d; border-radius:14px; padding:15px 17px; box-shadow:0 12px 30px rgba(0,0,0,.16); }
        .card:after { content:""; position:absolute; right:-25px; bottom:-45px; width:100px; height:100px; border-radius:50%; background:rgba(72,113,180,.07); }
        .cardTop { display:flex; justify-content:space-between; align-items:center; color:#72829a; font-size:11px; font-weight:800; letter-spacing:.8px; }
        .miniIcon { color:#52647e; font-size:14px; } .card strong { display:block; margin-top:8px; font-size:29px; letter-spacing:-1px; } .card small { display:block; margin-top:3px; color:#64748a; font-size:11px; }
        .card.buy strong,.buyText { color:#31d58a; } .card.sell strong,.sellText { color:#ff6680; }
        .toolbar { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:12px; }
        .toolbarLeft { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
        .tabs { display:flex; gap:5px; padding:4px; border:1px solid #1b283a; background:#0a111c; border-radius:10px; }
        .tab { border:0; background:transparent; color:#738299; padding:8px 12px; border-radius:7px; cursor:pointer; font-size:11px; font-weight:800; letter-spacing:.3px; }
        .tab:hover { color:#cbd5e4; } .tab.active { background:#1a2941; color:#f5f8fc; box-shadow:inset 0 0 0 1px #304665; }
        .modePill { padding:8px 11px; font-size:11px; }
        .searchBox { display:flex; align-items:center; gap:8px; width:280px; border:1px solid #223149; background:#0b1320; border-radius:9px; padding:0 11px; color:#63738b; }
        .searchBox span { font-size:18px; } .searchBox input { width:100%; border:0; outline:0; background:transparent; color:#dbe3ef; padding:9px 0; font-size:11px; } .searchBox input::placeholder { color:#53627a; }
        .error { margin-bottom:12px; padding:11px 14px; background:#2a151d; color:#ff9bac; border:1px solid #592733; border-radius:9px; font-size:12px; }
        .confirmWrap { max-width:1680px; margin:0 auto 12px; border:1px solid #2a4a3a; border-radius:14px; background:rgba(8,20,16,.96); overflow:hidden; }
        .confirmHead { padding:12px 16px; background:#0f2a1f; } .confirmHead h2 { margin:2px 0 4px; font-size:16px; color:#eafaf1; } .confirmHead p { margin:0; color:#8fb3a0; font-size:11.5px; }
        .confirmRow { display:grid; grid-template-columns:minmax(240px,1fr) 2fr minmax(180px,.9fr); gap:12px; align-items:center; padding:10px 16px; border-top:1px solid #1d3a2c; }
        .confirmRow.go { background:rgba(52,211,153,.06); }
        .confirmWho { display:flex; gap:10px; align-items:center; } .confirmRank { width:24px; height:24px; border-radius:50%; background:#1d3a2c; color:#eafaf1; display:flex; align-items:center; justify-content:center; font-weight:800; font-size:12px; }
        .confirmWho strong { color:#f0f5fb; font-size:14px; } .confirmWho small { display:block; margin-top:4px; color:#8fb3a0; font-size:11px; }
        .confirmChecks { display:flex; flex-wrap:wrap; gap:6px; } .confirmChecks span { padding:3px 8px; border-radius:6px; font-size:11px; font-weight:700; }
        .confirmChecks .ok { background:rgba(52,211,153,.15); color:#34d399; } .confirmChecks .no { background:rgba(248,113,113,.12); color:#f87171; }
        .confirmVerdict b { display:block; font-size:18px; } .confirmRow.go .confirmVerdict b { color:#34d399; } .confirmRow.wait .confirmVerdict b { color:#fbbf24; }
        .confirmVerdict small { display:block; color:#8fb3a0; font-size:11px; margin:2px 0; } .confirmVerdict .ltpTag { font-size:11.5px; color:#cfe3d8; } .confirmVerdict .ltpTag.profit em { color:#34d399; font-style:normal; font-weight:800; } .confirmVerdict .ltpTag.loss em { color:#f87171; font-style:normal; font-weight:800; }
        @media (max-width:900px) { .confirmRow { grid-template-columns:1fr; } }
        .confirmTone { padding:8px 16px; font-size:12px; color:#9cc3ad; background:rgba(255,255,255,.03); border-top:1px solid #1d3a2c; } .confirmTone.bear { color:#fca5a5; background:rgba(248,113,113,.08); } .confirmTone.bull { color:#34d399; }
        .confirmSellHead { padding:8px 16px; font-size:11px; font-weight:800; letter-spacing:.6px; color:#fca5a5; background:rgba(248,113,113,.06); border-top:1px solid #3a1d1d; }
        .confirmRow.sell { background:rgba(248,113,113,.07); } .confirmRow.sell .confirmVerdict b { color:#f87171; }
        .selectorWrap { max-width:1680px; margin:0 auto 12px; overflow:hidden; border:1px solid #1c293b; border-radius:14px; background:rgba(10,17,28,.96); box-shadow:0 12px 32px rgba(0,0,0,.16); }
        .selectorHead { display:flex; align-items:center; justify-content:space-between; gap:15px; padding:13px 16px; border-bottom:1px solid #1b2739; background:linear-gradient(180deg,#101a2a,#0c1421); }
        .selectorHead strong { display:block; color:#e7edf6; font-size:12px; letter-spacing:.8px; }
        .selectorHead span { display:block; margin-top:3px; color:#65758d; font-size:11px; }
        .selectorNote { color:#71829a; font-size:11px; white-space:nowrap; }
        .selectorGrid { display:grid; grid-template-columns:1fr 1fr; gap:1px; background:#1b2739; }
        .selectorPanel { background:#0b131f; min-width:0; }
        .selectorPanelTitle { display:flex; justify-content:space-between; align-items:center; padding:9px 13px; color:#71829a; font-size:11px; font-weight:800; letter-spacing:.7px; }
        .selectorPanelTitle b { color:#9eabc0; font-size:11px; }
        .selectorRow { display:grid; grid-template-columns:28px minmax(105px,160px) 1fr 75px; gap:9px; align-items:center; padding:9px 12px; border-top:1px solid #162233; }
        .selectorRank { width:23px; height:23px; display:grid; place-items:center; border-radius:6px; background:#141f2e; color:#9eabc0; font-size:11px; font-weight:900; }
        .selectorSymbol strong { display:block; color:#edf2f8; font-size:11px; }
        .selectorSymbol small { display:block; margin-top:2px; color:#61728a; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:11px; }
        .selectorReasons { display:flex; flex-wrap:wrap; gap:4px; }
        .selectorReasons span { padding:3px 5px; border:1px solid #25354b; border-radius:4px; background:#111b29; color:#8394ab; font-size:11px; white-space:nowrap; }
        .selectorReasons .alignmentChip { color:#61e5b3; border-color:#1e6048; background:#0d291f; }
        .alignmentCell { min-width:210px; max-width:300px; }
        .alignmentCell strong { color:#61e5b3; font-size:11px; }
        .alignmentCell div { display:flex; flex-wrap:wrap; gap:3px; margin-top:4px; }
        .alignmentCell div span { color:#b2d8c9; border:1px solid #244e42; border-radius:4px; padding:2px 4px; font-size:11px; }
        .alignmentCell small { display:block; color:#71829a; font-size:11px; margin-top:4px; }
        .selectorScore { display:grid; place-items:center; min-width:35px; padding:5px 4px; border-radius:6px; font-size:11px; font-weight:900; }
        .buyScore { color:#3cdda0; background:#0d291f; border:1px solid #1e6048; }
        .sellScore { color:#ff7189; background:#2a151c; border:1px solid #63303d; }
        .selectorEmpty { padding:17px 13px; color:#596a82; font-size:11px; }
        .watchlistWrap { max-width:1680px; margin:0 auto 12px; overflow:hidden; border:1px solid #1c293b; border-radius:14px; background:rgba(10,17,28,.96); box-shadow:0 12px 32px rgba(0,0,0,.16); }
        .watchlistHead { display:flex; align-items:center; justify-content:space-between; gap:15px; padding:13px 16px; border-bottom:1px solid #1b2739; background:linear-gradient(180deg,#101a2a,#0c1421); }
        .watchlistHead strong { display:block; color:#e7edf6; font-size:12px; letter-spacing:.8px; }
        .watchlistHead span { display:block; margin-top:3px; color:#65758d; font-size:11px; }
        .watchlistBadge { color:#aebbd0; background:#111d2d; border:1px solid #263850; border-radius:999px; padding:5px 9px; font-size:11px; font-weight:800; }
        .watchSingle { background:#0b131f; }
        .hotSingle { background:#0b131f; }
        .hotRow { display:grid; grid-template-columns:28px minmax(110px,170px) minmax(300px,1.1fr) minmax(300px,1.6fr) 42px; gap:9px; align-items:center; padding:10px 12px; border-top:1px solid #162233; }
        .hotMetrics { display:flex; flex-wrap:wrap; gap:4px; }
        .hotMetrics span { padding:3px 5px; border:1px solid #25354b; border-radius:4px; background:#111b29; color:#8394ab; font-size:11px; white-space:nowrap; }
        .hotNews { min-width:0; overflow:hidden; color:#7e8fa7; font-size:11px; }
        .hotNews span,.hotNews small { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
        .hotNews small { margin-top:4px; color:#52647d; font-size:11px; }
        .watchDirection { font-size:11px; font-weight:900; letter-spacing:.5px; }
        .watchPanel { background:#0b131f; min-width:0; }
        .watchPanelTitle { display:flex; justify-content:space-between; padding:9px 13px; color:#71829a; font-size:11px; font-weight:800; letter-spacing:.7px; }
        .watchPanelTitle b { color:#9eabc0; }
        .watchRow { display:grid; grid-template-columns:28px minmax(110px,170px) 55px 1fr 42px; gap:9px; align-items:center; padding:9px 12px; border-top:1px solid #162233; }
        .watchRank { width:23px; height:23px; display:grid; place-items:center; border-radius:6px; background:#141f2e; color:#9eabc0; font-size:11px; font-weight:900; }
        .watchSymbol strong { display:block; color:#edf2f8; font-size:11px; }
        .watchSymbol small { display:block; margin-top:2px; color:#61728a; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:11px; }
        .watchReasons { display:flex; flex-wrap:wrap; gap:4px; }
        .watchReasons span { padding:3px 5px; border:1px solid #25354b; border-radius:4px; background:#111b29; color:#8394ab; font-size:11px; white-space:nowrap; }
        .watchScore { display:grid; place-items:center; min-width:35px; padding:5px 4px; border-radius:6px; color:#d8e2ef; background:#151f2e; border:1px solid #2a3a51; font-size:11px; font-weight:900; }
        .watchPanel.buyPanel .watchScore { color:#3cdda0; background:#0d291f; border-color:#1e6048; }
        .watchPanel.sellPanel .watchScore { color:#ff7189; background:#2a151c; border-color:#63303d; }
        .watchEmpty { padding:17px 13px; color:#596a82; font-size:11px; }
        .tableWrap { overflow:hidden; background:rgba(10,17,28,.96); border:1px solid #1c293b; border-radius:14px; box-shadow:0 16px 45px rgba(0,0,0,.2); }
        .tableHead { display:flex; align-items:center; justify-content:space-between; padding:14px 16px; border-bottom:1px solid #1b2739; background:linear-gradient(180deg,#101a2a,#0c1421); }
        .tableHead strong { display:block; font-size:13px; color:#e5ebf4; } .tableHead span { color:#66768e; font-size:11px; margin-left:9px; }
        .legend { display:flex; gap:14px; color:#687890; font-size:11px; } .legend i { display:inline-block; width:6px; height:6px; border-radius:50%; margin-right:5px; } .legendBuy { background:#31d58a; } .legendSell { background:#ff6680; }
        .tableScroll { overflow:auto; max-height:calc(100vh - 330px); scrollbar-width:thin; scrollbar-color:#26364e #0a111b; }
        table { width:100%; border-collapse:separate; border-spacing:0; min-width:1200px; }
        th { position:sticky; top:0; z-index:2; background:#0d1725; border-bottom:1px solid #26354b; color:#6f8098; font-size:11px; text-align:left; letter-spacing:.65px; padding:10px 11px; white-space:nowrap; }
        th.right,.right { text-align:right; }
        .sortButton { width:100%; border:0; background:transparent; color:inherit; cursor:pointer; display:flex; align-items:center; gap:7px; justify-content:flex-start; font:inherit; letter-spacing:inherit; padding:0; text-align:inherit; }
        th.right .sortButton { justify-content:flex-end; } .sortButton:hover { color:#dbe5f3; } .sortButton span { color:#3f536e; font-size:11px; } th:hover .sortButton span { color:#8ca0ba; }
        tbody tr { transition:background .12s ease; } tbody tr:nth-child(even) { background:rgba(255,255,255,.012); } tbody tr:hover { background:rgba(50,105,170,.09); }
        td { padding:11px; border-bottom:1px solid #141f2e; color:#aebacd; font-size:11px; white-space:nowrap; vertical-align:middle; }
        tbody tr:last-child td { border-bottom:0; }
        .timeCell { color:#7f90a8; font-variant-numeric:tabular-nums; } .symbol { color:#f1f5fa; font-weight:800; } .symbol small { display:block; max-width:175px; overflow:hidden; text-overflow:ellipsis; margin-top:3px; color:#687990; font-size:11px; font-weight:500; }
        .signalBadge { display:inline-flex; flex-direction:column; align-items:center; min-width:67px; padding:4px 8px; border-radius:6px; line-height:1.05; border:1px solid; } .signalBadge b { font-size:11px; letter-spacing:.6px; } .signalBadge em { margin-top:2px; font-size:11px; font-style:normal; opacity:.65; }
        .buyBadge { color:#34db91; border-color:#1e6648; background:#0d251c; } .sellBadge { color:#ff7087; border-color:#68303e; background:#2a141b; }
        .tfBadge { display:inline-block; min-width:29px; text-align:center; padding:4px 6px; border-radius:5px; background:#151f30; border:1px solid #26364e; color:#aebbd0; font-size:11px; font-weight:800; }
        .score { display:inline-grid; place-items:center; min-width:35px; padding:4px 7px; border-radius:5px; font-weight:900; font-variant-numeric:tabular-nums; } .score.high { color:#42dda0; background:#0c2a20; border:1px solid #1a5b43; } .score.mid { color:#ffd27a; background:#2b2515; border:1px solid #62522b; } .score.low { color:#ff889c; background:#2a171e; border:1px solid #5a2936; }
        .grade { color:#bac6d8; font-size:11px; font-weight:700; } .sectorCell small { display:block; margin-top:3px; color:#64758d; font-size:11px; } .rankBadge { display:inline-block; padding:4px 6px; border-radius:5px; background:#151f2e; color:#91a1b8; font-size:11px; font-weight:800; } .rankBadge.top { color:#f0c56d; background:#2a2415; border:1px solid #5c4c27; }
        .num { font-variant-numeric:tabular-nums; color:#bdc8d8; } .sl { color:#ff8799; } .target { color:#65dba5; }
        .setupBadge { color:#8fa3be; background:#111b2a; border:1px solid #25354b; padding:4px 7px; border-radius:5px; font-size:11px; font-weight:800; letter-spacing:.4px; }
        .empty { height:220px; text-align:center; vertical-align:middle; color:#6c7c93; } .empty strong,.empty span { display:block; } .empty strong { color:#aebbd0; margin-bottom:6px; font-size:13px; } .empty span { font-size:11px; }
        .spinner { width:22px; height:22px; border:2px solid #26364d; border-top-color:#4d9cff; border-radius:50%; margin:0 auto 12px; animation:spin .8s linear infinite; } @keyframes spin { to { transform:rotate(360deg); } }
        footer { display:flex; justify-content:space-between; margin-top:10px; padding:0 2px; color:#53647b; font-size:11px; }
        @media (max-width:900px) { .page { padding:16px; } .header,.toolbar,.deskHead,.openingHead { align-items:flex-start; flex-direction:column; } .headerRight { width:100%; justify-content:space-between; } .cards { grid-template-columns:repeat(2,1fr); } .searchBox { width:100%; } .selectorGrid,.deskGrid,.openingContext { grid-template-columns:1fr; } .openingColumns,.outlookGrid { grid-template-columns:1fr; } .outlookPending .outlookRow { display:block; width:100%; border-right:0; } .filingsHead { align-items:flex-start; } .selectorHead { align-items:flex-start; flex-direction:column; } .selectorNote { white-space:normal; } .tableScroll { max-height:calc(100vh - 430px); } .evidenceStats { width:100%; grid-template-columns:repeat(2,1fr); } .detailGroup summary span { display:none; } }
      
        .topTrades { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin: 12px 0; }
        .topTradeCard { border: 1px solid rgba(255,255,255,.12); border-radius: 14px; padding: 14px 16px; display: grid; gap: 6px; }
        .topTradeCard.buy { border-color: rgba(52,211,153,.45); }
        .topTradeCard.sell { border-color: rgba(248,113,113,.45); }
        .topTradeSide { font-size: 11px; letter-spacing: .08em; opacity: .7; }
        .topTradeCard strong { font-size: 22px; }
        .topTradeNums { display: flex; gap: 16px; }
        .topTradeNums span { display: grid; font-size: 12px; opacity: .75; }
        .topTradeNums b { font-size: 15px; opacity: 1; }
        .topTradeEmpty { opacity: .5; }
        .collapsible { margin: 12px 0; }
        .collapsible > summary { cursor: pointer; padding: 10px 14px; border-radius: 10px; background: rgba(255,255,255,.04); font-weight: 600; }
        .moreReasons { display: inline-block; }
        .moreReasons summary { cursor: pointer; display: inline; opacity: .7; font-size: 12px; }

        .pinePanel { margin: 14px 0; padding: 14px 16px; border: 1px solid rgba(255,255,255,.12); border-radius: 14px; }
        .pinePanelHead { display: flex; justify-content: space-between; gap: 12px; }
        .pinePanelHint { display: block; opacity: .65; margin: 4px 0 10px; }
        .pineRows { display: grid; gap: 6px; }
        .pineRow { display: grid; grid-template-columns: 56px 1fr 1.2fr repeat(5, auto); gap: 10px; align-items: center; font-size: 13px; padding: 6px 8px; border-radius: 8px; background: rgba(255,255,255,.03); }
        .pineRow.both { background: rgba(52,211,153,.12); }
        .pineRow.top-pick { background: rgba(250,204,21,.12); }
        .pineTime { opacity: .7; }
        .brahmosBadge { margin-left: 8px; padding: 2px 6px; border-radius: 6px; font-size:11px; font-weight: 700; letter-spacing: .06em; background: #fb923c; color: #111827; }
        .topTradeCard.confluenceHot { box-shadow: 0 0 0 2px #fb923c inset, 0 0 18px rgba(251,146,60,.25); }
        .pineRow.confluenceHot { background: rgba(251,146,60,.14); box-shadow: inset 3px 0 0 #fb923c; }
        .ltpTag { display: inline-flex; gap: 6px; align-items: baseline; white-space: nowrap; }
        .ltpTag em { font-style: normal !important; font-weight: 700; }
        .ltpTag.profit, .ltpTag.profit b, .ltpTag.profit em, .ltpBlock.profit b { color: #34d399 !important; }
        .ltpTag.loss, .ltpTag.loss b, .ltpTag.loss em, .ltpBlock.loss b { color: #f87171 !important; }
        .pineRow.brahmosList { background: rgba(251,146,60,.10); box-shadow: inset 3px 0 0 #fb923c; }
        .pineRow.watch { opacity: .92; }
        .watchRows { margin-bottom: 8px; }
        .exportBar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin: 8px 0 4px; font-size: 13px; color: #9fb0c7; }
        .exportBar a { padding: 5px 12px; border-radius: 8px; background: #16a34a; color: #fff; font-weight: 700; text-decoration: none; }
        .exportMsg { font-style: normal; color: #facc15; }
        .exportBar a:hover { background: #15803d; }
        .aListGrid { display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap: 8px; margin-top: 10px; }
        .aListGrid .tvCard { margin-bottom: 0; }
        .aListWarn { margin: 8px 0 0; padding: 8px 12px; border-radius: 8px; background: rgba(250,204,21,.12); border: 1px solid rgba(250,204,21,.45); color: #facc15; font-size: 13px; font-weight: 700; }
        .tvCard.sectorFull { opacity: .55; }
        .tvCard.tierB { opacity: .82; }
        .tvCard.dimmed { opacity: .5; }
        .rawToggle { margin: 10px 0; padding: 8px 14px; border-radius: 8px; border: 1px solid rgba(148,163,184,.35); background: rgba(148,163,184,.12); color: #e2e8f0; font-weight: 700; cursor: pointer; }
        .aListTier { font-size: 11px; font-weight: 800; padding: 2px 7px; border-radius: 6px; }
        .aListTier.A { background: #facc15; color: #1a1a1a; }
        .aListTier.B { background: rgba(148,163,184,.25); color: #cbd5e1; }
        .aListTag { font-size:11px; font-weight: 800; padding: 2px 6px; border-radius: 6px; background: rgba(148,163,184,.2); color: #cbd5e1; letter-spacing: .04em; }
        .aListTag.noise { background: rgba(248,113,113,.18); color: #fca5a5; }
        .rtRepeat { font-size: 11px; color: #9fb0c7; margin-left: 6px; }
        .rtCluster { font-size:11px; font-weight: 800; padding: 2px 6px; border-radius: 6px; margin-left: 6px; background: rgba(250,204,21,.16); color: #facc15; }
        .aListWhy { font-size: 12px; font-weight: 700; color: #facc15; }
        .aListWhy em { font-style: normal; font-weight: 500; color: #9fb0c7; }
        .tvCols { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 10px; align-items: start; }
        @media (max-width: 900px) { .tvCols { grid-template-columns: 1fr; } }
        .tvColHead { display: flex; justify-content: space-between; font-weight: 800; font-size: 13px; letter-spacing: .06em; padding: 6px 10px; border-radius: 8px; margin-bottom: 6px; }
        .tvColHead.buy { background: rgba(34,197,94,.14); color: #4ade80; }
        .tvColHead.sell { background: rgba(239,68,68,.14); color: #f87171; }
        .tvEmpty { font-size: 12px; opacity: .6; padding: 8px 10px; }
        .tvCard { padding: 8px 10px; border-radius: 10px; background: rgba(255,255,255,.035); border-left: 3px solid transparent; margin-bottom: 6px; display: grid; gap: 6px; }
        .tvCard.buy { border-left-color: #22c55e; }
        .tvCard.sell { border-left-color: #ef4444; }
        .tvCard.bv9 { background: rgba(251,146,60,.10); border-left-color: #fb923c; }
        .tvCard.al { box-shadow: 0 0 0 1px rgba(250,204,21,.55) inset; }
        .tvTop { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
        .tvTime { font-size: 12px; opacity: .65; font-variant-numeric: tabular-nums; }
        .tvSym { font-size: 14px; }
        .tvLtp { margin-left: auto; font-size: 12px; }
        .tvMid { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
        .tvChip { display: inline-grid; gap: 1px; width: fit-content; padding: 3px 9px; border-radius: 6px; font-size: 11px; font-weight: 700; letter-spacing: .03em; color: #fff; line-height: 1.35; }
        .tvChip.buy { background: #16a34a; }
        .tvChip.sell { background: #dc2626; }
        .tvChip.star { background: #f59e0b; }
        .tvNums { display: flex; gap: 12px; font-size: 12px; color: #9fb0c7; flex-wrap: wrap; }
        .tvNums b { color: #e5edf7; }
        .alignedBadge { margin-left: 8px; padding: 2px 6px; border-radius: 6px; font-size:11px; font-weight: 700; letter-spacing: .06em; background: #facc15; color: #111827; }
        .topTradeCard.aligned, .pineRow.aligned { box-shadow: 0 0 0 2px #facc15 inset; }
        .pineRow.aligned { background: rgba(250,204,21,.14); }
        .pineKind { font-size: 11px; letter-spacing: .04em; opacity: .85; }
        @media (max-width: 640px) { .pineRow { grid-template-columns: 1fr 1fr; } }
        @media (max-width: 640px) { .topTrades { grid-template-columns: 1fr; } }
`}</style>
      <style jsx global>{`
        /* ---- SIS / SWING (global: rows are rendered by helper functions, so scoped css would not reach them) ---- */
        .sisAlert { max-width:1680px; margin:0 auto 12px; padding:10px 16px; display:flex; flex-wrap:wrap; gap:8px; align-items:center; border:1px solid #d4a72c; border-radius:12px; background:linear-gradient(90deg, rgba(250,204,21,.18), rgba(8,20,16,.96) 70%); box-shadow:0 0 22px rgba(250,204,21,.22); }
        .sisAlertTitle { font-size:11px; font-weight:900; letter-spacing:.14em; color:#facc15; margin-right:8px; }
        .sisChip { padding:5px 12px; border-radius:999px; font-size:12px; font-weight:800; letter-spacing:.02em; }
        .sisChip.pick { background:#facc15; color:#111827; animation: sisPulse 1.6s ease-in-out infinite; }
        .sisChip.swing { background:#22d3ee; color:#06222b; }
        .sisChip.nazar { background:rgba(167,139,250,.16); color:#c4b5fd; border:1px solid #6d5fd0; }
        .sisChip.nazar.sell { background:rgba(248,113,113,.12); color:#fca5a5; border-color:#a04545; }
        @keyframes sisPulse { 0%,100% { box-shadow:0 0 0 0 rgba(250,204,21,.7); } 50% { box-shadow:0 0 0 7px rgba(250,204,21,0); } }
        .sisBadge { display:inline-block; margin-left:8px; padding:2px 8px; border-radius:6px; font-size:11px; font-weight:900; letter-spacing:.06em; white-space:nowrap; vertical-align:middle; }
        .sisBadge.pick { background:#facc15; color:#111827; box-shadow:0 0 12px rgba(250,204,21,.85); }
        .sisBadge.swing { background:#22d3ee; color:#06222b; }
        .sisBadge.nazar, .sisBadge.sis { background:#a78bfa; color:#1e1b4b; }
        .sisWrap { max-width:1680px; margin:0 auto 12px; border:1px solid #8a6d1f; border-radius:14px; background:rgba(16,14,6,.96); overflow:hidden; box-shadow:0 12px 32px rgba(0,0,0,.2); }
        .sisWrap .confirmHead { border-bottom:1px solid #3a3210; background:linear-gradient(180deg,#1b1706,#141104); }
        .sisWrap .confirmHead .deskKicker { color:#facc15; }
        .sisSubHead { padding:9px 18px; font-size:11px; font-weight:800; letter-spacing:.1em; border-top:1px solid #3a3210; } .sisSubHead small { margin-left:12px; font-weight:500; letter-spacing:0; opacity:.7; }
        .sisSubHead.swing { color:#67e8f9; background:rgba(34,211,238,.06); } .sisSubHead.nazar { color:#c4b5fd; background:rgba(167,139,250,.06); }
        .sisRow { display:grid; grid-template-columns:minmax(240px,1.2fr) minmax(320px,2fr) minmax(200px,1fr); gap:18px; align-items:center; padding:12px 18px; border-top:1px solid #2c260c; }
        .sisRow:hover { background:rgba(255,255,255,.02); }
        .sisRow.pick { background:rgba(250,204,21,.08); box-shadow:inset 3px 0 0 #facc15; }
        .sisRow.swing.buy { box-shadow:inset 3px 0 0 #22c55e; } .sisRow.swing.sell { box-shadow:inset 3px 0 0 #ef4444; }
        .sisName { display:flex; align-items:center; flex-wrap:wrap; gap:8px; } .sisName strong { font-size:16px; letter-spacing:.01em; color:#f1f5f9; }
        .sisSide { padding:2px 8px; border-radius:5px; font-size:11px; font-weight:900; letter-spacing:.06em; } .sisSide.buy { background:#15803d; color:#fff; } .sisSide.sell { background:#b91c1c; color:#fff; }
        .sisStar { padding:2px 8px; border-radius:5px; font-size:11px; font-weight:900; letter-spacing:.06em; background:#facc15; color:#111827; }
        .sisMeta { display:flex; flex-wrap:wrap; gap:4px 12px; margin-top:5px; font-size:11px; color:#94a3b8; } .sisMeta .ok { color:#34d399; font-weight:800; } .sisMeta .no { color:#f87171; font-weight:800; }
        .sisLevels { display:grid; grid-template-columns:repeat(4,1fr); gap:8px; }
        .sisLevels div { padding:6px 10px; border-radius:8px; background:rgba(255,255,255,.04); border:1px solid rgba(255,255,255,.06); }
        .sisLevels label { display:block; font-size:11px; font-weight:800; letter-spacing:.1em; color:#8b98ab; margin-bottom:2px; white-space:nowrap; }
        .sisLevels b { font-size:14px; font-variant-numeric:tabular-nums; color:#e5e7eb; } .sisLevels b.neg { color:#fca5a5; } .sisLevels b.pos { color:#86efac; }
        .sisStatus { display:flex; flex-direction:column; gap:3px; } .sisStatus b { font-size:13px; } .sisStatus.go b { color:#34d399; } .sisStatus.warn b { color:#fbbf24; } .sisStatus.bad b { color:#f87171; } .sisStatus.done b { color:#67e8f9; }
        .sisStatus .ltpTag { font-size:12px; color:#cbd5e1; font-variant-numeric:tabular-nums; } .sisStatus .ltpTag em { font-style:normal; font-weight:800; margin-left:4px; } .sisStatus .ltpTag.profit em { color:#34d399; } .sisStatus .ltpTag.loss em { color:#f87171; }
        .sisNazar { display:flex; flex-wrap:wrap; gap:8px; padding:12px 18px; }
        @media (max-width:1000px) { .sisRow { grid-template-columns:1fr; gap:10px; } .sisLevels { grid-template-columns:repeat(2,1fr); } }
        /* classes used by helper functions whose JSX is outside the scoped style above */
        .pineRow.watch { display: grid; grid-template-columns: 56px 1fr 1.2fr repeat(3, auto); gap: 10px; align-items: center; font-size: 13px; padding: 6px 8px; border-radius: 8px; background: rgba(255,255,255,.03); }
        .pineRow.watch .pineTime { opacity: .7; }
        .pineRow.watch .pineKind { font-size: 11px; letter-spacing: .04em; opacity: .85; }
        .alignedBadge { margin-left: 8px; padding: 2px 6px; border-radius: 6px; font-size:11px; font-weight: 700; letter-spacing: .06em; background: #facc15; color: #111827; }
      `}</style>
    </main>
  );
}

