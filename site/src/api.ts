import { SPEC_FIELDS } from "./specSchema.generated";
import type {
  IndexRow,
  PriceHistoryFile,
  Product,
  ProductSpecs,
  QaFile,
  SiteMeta,
  SpecReport,
} from "./types";

// Same-origin relative paths — works in `vite dev` and in the built site
// alike, because scripts/copy-data.mjs copies data/site/*.json into
// public/data/site/ before both. No backend, no CORS, no GitHub dependency
// at request time.
const DATA_BASE = "/data/site";

// fetch() has no built-in timeout: on a stalled connection the promise
// pends forever and the page sits on its loading state. Bound every
// request so a stuck network becomes an error with a retry instead.
const FETCH_TIMEOUT_MS = 20000;

async function fetchJson<T>(path: string): Promise<T> {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(path, { signal: ctrl.signal });
    if (!res.ok) {
      throw new Error(`Failed to fetch ${path}: ${res.status}`);
    }
    return (await res.json()) as T;
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error(`Timed out fetching ${path}`, { cause: err });
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
  }
}

/**
 * The site JSON elides null spec values (a motherboard carries ~30 fields and
 * most are null; shipping them all, ~4 bytes each, is what pushed the files
 * past the size guard). Re-expand from the generated schema so downstream code
 * always sees the FULL, fixed per-category key set — unknown = `null`.
 */
function expandSpecs(category: string, specs: ProductSpecs | undefined): ProductSpecs {
  const out: ProductSpecs = {};
  for (const field of SPEC_FIELDS[category] ?? []) {
    out[field.name] = specs && field.name in specs ? specs[field.name] : null;
  }
  // Any extra keys (shouldn't happen: one schema) are kept rather than hidden.
  if (specs) {
    for (const [key, value] of Object.entries(specs)) {
      if (!(key in out)) out[key] = value;
    }
  }
  return out;
}

let metaPromise: Promise<SiteMeta> | null = null;
let qaPromise: Promise<QaFile> | null = null;
let specReportPromise: Promise<SpecReport | null> | null = null;
let indexPromise: Promise<IndexRow[]> | null = null;
const categoryPromises = new Map<string, Promise<Product[]>>();
const historyPromises = new Map<string, Promise<PriceHistoryFile | null>>();

export function loadMeta(): Promise<SiteMeta> {
  if (!metaPromise) {
    const promise = fetchJson<SiteMeta>(`${DATA_BASE}/meta.json`);
    metaPromise = promise;
    // Evict on failure (same pattern as loadIndex): one transient error must
    // not reject this loader for the rest of the session.
    promise.catch(() => {
      if (metaPromise === promise) metaPromise = null;
    });
  }
  return metaPromise;
}

export function loadQa(): Promise<QaFile> {
  if (!qaPromise) {
    const promise = fetchJson<QaFile>(`${DATA_BASE}/qa.json`);
    qaPromise = promise;
    promise.catch(() => {
      if (qaPromise === promise) qaPromise = null;
    });
  }
  return qaPromise;
}

/**
 * Resolve a retired product id to the product that now holds its listings
 * (data/site/meta.json `pid_aliases`, plan §3.6). Returns null when the id
 * was never aliased (a genuinely removed listing, or an older deploy with
 * no map). Chains are already collapsed by the scraper, but the loop stays
 * bounded in case an old file carries a cycle.
 */
export async function resolveProductAlias(productId: string, strict = false): Promise<string | null> {
  try {
    const meta = await loadMeta();
    const aliases = meta.pid_aliases;
    if (!aliases) return null;
    let current = productId;
    const seen = new Set<string>([productId]);
    for (let hop = 0; hop < 8; hop += 1) {
      const next = aliases[current];
      if (!next || next === current) break;
      if (seen.has(next)) return null; // cycle: no live successor exists
      seen.add(next);
      current = next;
    }
    // Still aliasing after the hop budget: the chain is truncated, so
    // `current` is itself a retired id — report unresolved, not a guess.
    const tail = aliases[current];
    if (tail && tail !== current) return null;
    return current === productId ? null : current;
  } catch (err) {
    if (strict) throw err;
    return null;
  }
}

/**
 * Spec coverage dashboard for the current run (data/site/spec_report.json).
 * Resolves null when the file is absent (an older deploy) so a page can hide
 * the panel instead of erroring.
 */
export function loadSpecReport(): Promise<SpecReport | null> {
  if (!specReportPromise) {
    const promise = fetchJson<SpecReport>(`${DATA_BASE}/spec_report.json`).catch(() => null);
    specReportPromise = promise;
    // A null (absent file / transient failure) is not cached: a later deploy
    // or recovered network should be picked up on the next call (loadHistory
    // does the same). Concurrent callers still share the in-flight promise.
    void promise.then((report) => {
      if (report === null && specReportPromise === promise) specReportPromise = null;
    });
  }
  return specReportPromise;
}

/**
 * Compact global lookup (data/site/index.json): one [id, category,
 * min_price, brand, name] row per product. Cached per session with the
 * same evict-on-failure pattern as loadCategory — a failed first fetch
 * retries instead of poisoning every later search.
 */
export function loadIndex(): Promise<IndexRow[]> {
  if (!indexPromise) {
    const promise = fetchJson<IndexRow[]>(`${DATA_BASE}/index.json`);
    indexPromise = promise;

    // Same evict-on-failure as loadCategory: a transient failure must
    // retry on the next search instead of failing forever.
    promise.catch(() => {
      if (indexPromise === promise) {
        indexPromise = null;
      }
    });
  }
  return indexPromise;
}

export function loadCategory(category: string): Promise<Product[]> {
  let promise = categoryPromises.get(category);
  if (!promise) {
    promise = fetchJson<Product[]>(`${DATA_BASE}/${category}.json`).then(
      (products) =>
        products.map((product) => ({
          ...product,
          specs: expandSpecs(product.category || category, product.specs),
        }))
    );
    categoryPromises.set(category, promise);

    // A transient failure (offline, a slow deploy mid-fetch) would
    // otherwise cache the *rejected* promise forever — every future call
    // for this category would keep re-throwing the same stale error for
    // the rest of the session, even once the network recovers. Evict on
    // failure so the next call retries instead.
    promise.catch(() => {
      if (categoryPromises.get(category) === promise) {
        categoryPromises.delete(category);
      }
    });
  }
  return promise;
}

/**
 * Per-category price history (data/site/history/<category>.json).
 * Resolves null when the file is absent (fresh category, old deploy) so
 * the product page simply hides the chart instead of erroring.
 */
export function loadHistory(category: string): Promise<PriceHistoryFile | null> {
  const cached = historyPromises.get(category);
  if (cached) return cached;
  // The in-flight promise is shared (price chart + price-drop badges ask at
  // the same time), but a miss is dropped so a deploy that publishes history
  // later, or a transient failure, is retried on the next page.
  const promise = fetchJson<PriceHistoryFile>(`${DATA_BASE}/history/${category}.json`).catch(
    () => null
  );
  historyPromises.set(category, promise);
  void promise.then((file) => {
    if (file === null && historyPromises.get(category) === promise) {
      historyPromises.delete(category);
    }
  });
  return promise;
}
