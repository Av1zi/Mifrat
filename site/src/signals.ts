import { loadRecentHistory } from "./api";
import type { PriceHistoryFile } from "./types";

/**
 * Price-drop signals, derived only from data/site/history/<category>.json.
 * A product gets a signal only when its recorded history is long enough to
 * mean something; nothing here is estimated or invented.
 */
export interface PriceSignal {
  /** Today's lowest price across vendors. */
  current: number;
  /** Median of that vendor's price over the window. */
  typical: number;
  /** Percent below `typical` (0 when not below). */
  dropPct: number;
  /** Today's price is the lowest of the window and was higher at some point. */
  lowest: boolean;
  /** Days with a price for that vendor inside the window. */
  days: number;
}

export const SIGNAL_WINDOW_DAYS = 30;
/** Fewer recorded days than this is a blip, not a trend (half that for a one-week window). */
const MIN_DAYS = 7;
const minDaysFor = (windowDays: number): number => Math.min(MIN_DAYS, Math.ceil(windowDays / 2));
/** Smaller moves are noise. */
export const MIN_DROP_PCT = 5;
const MIN_LOW_GAP = 0.02;
/** A vendor missing from a snapshot keeps its last price for this many days. */
export const GAP_FILL_DAYS = 7;

/** One vendor's prices over the window, short gaps carried forward, null where unknown. */
function filledSeries(prices: Array<number | null>, from: number, end: number): Array<number | null> {
  const out: Array<number | null> = new Array<number | null>(end - from).fill(null);
  let last: number | null = null;
  let gap = 0;
  // Start a little before the window so a gap at its edge can be filled.
  for (let i = Math.max(0, from - GAP_FILL_DAYS); i < end; i++) {
    const price = prices[i];
    if (typeof price === "number" && price > 0) {
      last = price;
      gap = 0;
    } else if (last !== null && ++gap > GAP_FILL_DAYS) {
      last = null;
    }
    if (i >= from) out[i - from] = last;
  }
  return out;
}

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = sorted.length >> 1;
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/**
 * The signal follows the vendor that holds today's lowest price and looks at
 * that vendor's own series. A cross-vendor "lowest per day" would read a
 * cheaper store appearing in the data as a price drop, which it is not.
 */
function signalFor(
  file: PriceHistoryFile,
  series: Record<string, Array<number | null>>,
  windowDays: number
): PriceSignal | null {
  const end = file.dates.length;
  const lastDate = Date.parse(file.dates[end - 1] ?? "");
  if (!Number.isFinite(lastDate)) return null;
  let from = end - 1;
  while (from > 0 && (lastDate - Date.parse(file.dates[from - 1])) / 86_400_000 < windowDays) from--;

  // Vendor order is a JSON serialization detail, never a signal input:
  // sort names so a tie on today's price resolves the same way for every
  // key order, and try each tied vendor until one carries a signal.
  const vendors = Object.entries(series)
    .filter(([, prices]) => Array.isArray(prices))
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([, prices]) => filledSeries(prices, from, end));
  const today = vendors.map((v) => v[v.length - 1]);
  const current = Math.min(...today.filter((p): p is number => p !== null));
  if (!Number.isFinite(current)) return null;

  // Lowest of every vendor on every day of the window, not just of its own.
  const windowLow = Math.min(...vendors.flat().filter((p): p is number => p !== null));

  for (const tied of vendors) {
    if (tied[tied.length - 1] !== current) continue;
    const own = tied.filter((p): p is number => p !== null);
    if (own.length < minDaysFor(windowDays)) continue;
    const typical = median(own);
    const high = Math.max(...own);
    const dropPct = Math.max(0, Math.round(((typical - current) / typical) * 100));
    const lowest = current <= windowLow && (high - current) / high >= MIN_LOW_GAP;
    if (dropPct < MIN_DROP_PCT && !lowest) continue;
    return { current, typical: Math.round(typical), dropPct, lowest, days: own.length };
  }
  return null;
}

/** Every product of the file that currently carries a signal. */
export function computeSignals(file: PriceHistoryFile, windowDays = SIGNAL_WINDOW_DAYS): Map<string, PriceSignal> {
  const out = new Map<string, PriceSignal>();
  if (!Array.isArray(file.dates) || file.dates.length < minDaysFor(windowDays)) return out;
  for (const [id, entry] of Object.entries(file)) {
    if (id === "dates" || id === "timestamps" || Array.isArray(entry) || !entry?.v) continue;
    const signal = signalFor(file, entry.v, windowDays);
    if (signal) out.set(id, signal);
  }
  return out;
}

const cache = new Map<string, Promise<Map<string, PriceSignal>>>();

/** Signals per product id for a category; empty when there is no history file. */
export function loadSignals(category: string, windowDays = SIGNAL_WINDOW_DAYS): Promise<Map<string, PriceSignal>> {
  const key = `${category}:${windowDays}`;
  let promise = cache.get(key);
  if (!promise) {
    // A missing history file resolves empty here, but must not be cached as
    // the final answer: loadRecentHistory already evicts its own null, so evict
    // ours too and let the next call retry (transient failure or a deploy
    // that publishes history later). A file that loaded but simply carries
    // no signals IS cached.
    const inner = loadRecentHistory(category).then((file) =>
      file ? computeSignals(file, windowDays) : null
    );
    promise = inner.then((signals) => signals ?? new Map());
    cache.set(key, promise);
    const evict = () => {
      if (cache.get(key) === promise) cache.delete(key);
    };
    inner.then((signals) => {
      if (signals === null) evict();
    }, evict);
  }
  return promise;
}
