// Was the stop or target of a signal touched? A price that comes back must not re-open the trade, so the worker's
// candle record (`hit`) counts together with the latest price.
export function levelState(side: "BUY" | "SELL", ltp: number | null, sl: number, t1: number, hit?: string | null) {
  const dir = side === "BUY" ? 1 : -1;
  const recorded = String(hit ?? "").toUpperCase();
  const stopped = ["STOP", "SL", "AMBIGUOUS"].includes(recorded);
  const reached = ["TARGET", "T1"].includes(recorded);
  return {
    brokeSl: stopped || (!reached && ltp != null && sl > 0 && (ltp - sl) * dir <= 0),
    pastT1: reached || (!stopped && ltp != null && t1 > 0 && (ltp - t1) * dir >= 0),
  };
}

type Scored = { signal: { score: number | null; metadata?: { full_result?: { prime_score?: number | null } } } };
// Score at signal time. The `score` column is rewritten with the current sector bonus whenever the app restarts, which would reshuffle the cards.
const signalScore = (x: Scored) => Number(x.signal.metadata?.full_result?.prime_score ?? x.signal.score ?? 0);
/** Higher score first; 0 when equal, so the caller can add its own tie-breakers. */
export const byScore = (a: Scored, b: Scored) => signalScore(b) - signalScore(a);
