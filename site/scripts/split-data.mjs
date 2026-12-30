// Splits the pipeline's site JSON into what every page needs and what only
// some pages need. Runs at build time (copy-data.mjs), so data/site/ and the
// Python checks over it keep one format.

/** Must cover SIGNAL_WINDOW_DAYS (src/signals.ts). */
export const RECENT_WINDOW_DAYS = 30;
/** Must cover GAP_FILL_DAYS (src/signals.ts): snapshots read before the window. */
export const RECENT_LEAD_SNAPSHOTS = 7;

/** The retired-id map is ~99% of meta.json, and only an unknown id needs it. */
export const splitMeta = (meta) => {
  const { pid_aliases: aliases = {}, ...rest } = meta;
  return { meta: rest, aliases };
};

/**
 * The tail of a price history that the price-drop signals read. The full file
 * grows by a day every night; this one does not.
 */
export const recentHistory = (file) => {
  const dates = Array.isArray(file.dates) ? file.dates : [];
  const last = Date.parse(dates.at(-1) ?? "");
  if (!Number.isFinite(last)) return { dates: [] };
  let from = dates.length - 1;
  while (from > 0 && (last - Date.parse(dates[from - 1])) / 86_400_000 < RECENT_WINDOW_DAYS) from--;
  from = Math.max(0, from - RECENT_LEAD_SNAPSHOTS);
  const out = { dates: dates.slice(from) };
  for (const [id, entry] of Object.entries(file)) {
    if (id === "dates" || id === "timestamps" || Array.isArray(entry) || !entry?.v) continue;
    const series = Object.entries(entry.v)
      .map(([vendor, prices]) => [vendor, prices.slice(from)])
      .filter(([, prices]) => prices.some((price) => price !== null));
    if (series.length > 0) out[id] = { v: Object.fromEntries(series) };
  }
  return out;
};
