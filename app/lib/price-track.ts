// Where a price sits between the stop (0%) and T1 (100%). Works for BUY and SELL, because stop and T1 swap sides together.
export type Track = { entry: number; now: number; up: boolean };
const clamp = (x: number) => Math.min(98, Math.max(2, x));

export function priceTrack(entry: number | null, stop: number | null, t1: number | null, now: number | null): Track | null {
  if (entry == null || stop == null || t1 == null || now == null || ![entry, stop, t1, now].every(Number.isFinite) || t1 === stop) return null;
  const at = (price: number) => (price - stop) / (t1 - stop) * 100;
  return { entry: clamp(at(entry)), now: clamp(at(now)), up: at(now) >= at(entry) };
}
