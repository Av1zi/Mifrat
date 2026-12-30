import { HIDDEN_CATEGORY } from "./i18n";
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

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(path, { ...init, signal: ctrl.signal });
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
let aliasesPromise: Promise<Record<string, string>> | null = null;
let indexPromise: Promise<IndexRow[]> | null = null;
const categoryPromises = new Map<string, Promise<Product[]>>();
/** Keyed by path under /data/site/history. */
const historyPromises = new Map<string, Promise<PriceHistoryFile | null>>();

export function loadMeta(): Promise<SiteMeta> {
  if (!metaPromise) {
    const promise = fetchJson<SiteMeta>(`${DATA_BASE}/meta.json`).then((meta) =>
      meta.categories
        ? { ...meta, categories: meta.categories.filter((c) => c.id !== HIDDEN_CATEGORY) }
        : meta
    );
    metaPromise = promise;
    // Evict on failure (same pattern as loadIndex): one transient error must
    // not reject this loader for the rest of the session.
    promise.catch(() => {
      if (metaPromise === promise) metaPromise = null;
    });
  }
  return metaPromise;
}

/**
 * Retired product id -> the product that now holds its listings (§3.6). Saved
 * builds and bookmarks outlive a catalog rework, so an unknown id is resolved
 * through this map before it is treated as gone. scripts/copy-data.mjs takes it
 * out of meta.json: every page loads that file, few ever need this one.
 */
export function loadAliases(): Promise<Record<string, string>> {
  if (!aliasesPromise) {
    const promise = fetchJson<Record<string, string>>(`${DATA_BASE}/aliases.json`);
    aliasesPromise = promise;
    promise.catch(() => {
      if (aliasesPromise === promise) aliasesPromise = null;
    });
  }
  return aliasesPromise;
}

export function loadQa(): Promise<QaFile> {
  // Read fresh on every call so an admin reload never reuses an earlier
  // session's sample. Failures still reject and can be retried.
  return fetchJson<QaFile>("/admin/data/qa.json", {
    credentials: "same-origin",
    cache: "no-store",
  });
}

/**
 * Resolve a retired product id to the product that now holds its listings
 * (loadAliases). Returns null when the id was never aliased (a genuinely
 * removed listing) or, unless `strict`, when the map did not load. Chains are
 * already collapsed by the scraper, but the loop stays bounded in case an old
 * file carries a cycle.
 */
export async function resolveProductAlias(productId: string, strict = false): Promise<string | null> {
  try {
    const aliases = await loadAliases();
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
 * Spec coverage dashboard for the current run (/admin/data/spec_report.json).
 * Resolves null when the file is absent (an older deploy) so a page can hide
 * the panel instead of erroring. Read fresh on every call so an admin reload
 * sees the latest run.
 */
export function loadSpecReport(): Promise<SpecReport | null> {
  return fetchJson<SpecReport>("/admin/data/spec_report.json", {
    credentials: "same-origin",
    cache: "no-store",
  }).catch(() => null);
}

/**
 * Compact global lookup (data/site/index.json): one [id, category,
 * min_price, brand, name] row per product. Cached per session with the
 * same evict-on-failure pattern as loadCategory — a failed first fetch
 * retries instead of poisoning every later search.
 */
export function loadIndex(): Promise<IndexRow[]> {
  if (!indexPromise) {
    const promise = fetchJson<IndexRow[]>(`${DATA_BASE}/index.json`).then((rows) =>
      rows.filter((row) => row[1] !== HIDDEN_CATEGORY)
    );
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
  return loadHistoryFile(category);
}

/**
 * The last weeks of the same history, enough for the price-drop signals
 * (scripts/split-data.mjs). A full history already on its way is reused.
 */
export function loadRecentHistory(category: string): Promise<PriceHistoryFile | null> {
  return historyPromises.get(category) ?? loadHistoryFile(`recent/${category}`);
}

function loadHistoryFile(name: string): Promise<PriceHistoryFile | null> {
  const cached = historyPromises.get(name);
  if (cached) return cached;
  // The in-flight promise is shared (price chart + price-drop badges ask at
  // the same time), but a miss is dropped so a deploy that publishes history
  // later, or a transient failure, is retried on the next page.
  const promise = fetchJson<PriceHistoryFile>(`${DATA_BASE}/history/${name}.json`).catch(
    () => null
  );
  historyPromises.set(name, promise);
  void promise.then((file) => {
    if (file === null && historyPromises.get(name) === promise) {
      historyPromises.delete(name);
    }
  });
  return promise;
}
