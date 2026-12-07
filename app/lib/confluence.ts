// Brahmos x Prime confluence, computed from today's pine_signals rows and confirmed PT signals.
//
// A stock has CONFLUENCE when a Brahmos V9 BUY (until 09:45) and at least one signal from the
// Prime family (Prime Technical, PRIME x S1 incl. TOP PICK, Morning Movers) exist the same day.

export type PineRow = {
  id: number; script: "PXS1" | "MORNING" | "BRAHMOS" | "RT"; symbol: string; kind: string; bar_time: string;
  price: number | null; entry: number | null; stop_loss: number | null; target1: number | null;
  target2: number | null; note: string | null;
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

// A stock is on the Brahmos V9 list when it has a Brahmos setup (watch) or a Brahmos signal today.
export const onBrahmosList = (c: SymbolConfluence | undefined) => !!c && (!!c.brahmos || !!c.brahmosWatch);
