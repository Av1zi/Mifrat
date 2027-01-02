import { POPULAR_ENABLED } from "./popular";
import { readItem, writeItem } from "./storage";
import type { Currency, Lang, Region, SortKey } from "./types";

const LANG_KEY = "mifrat:lang";
const CURRENCY_KEY = "mifrat:currency";
const REGION_KEY = "mifrat:region";
const BUILD_KEY = "mifrat:build";
const THEME_KEY = "mifrat:theme";
const VIEW_KEY = "mifrat:view";

export type Theme = "light" | "dark";

function getTheme(): Theme {
  // Light-first: dark is an explicit choice, never inferred from the OS.
  return readItem(THEME_KEY) === "dark" ? "dark" : "light";
}

export function setTheme(theme: Theme): void {
  writeItem(THEME_KEY, theme);
  document.documentElement.dataset.theme = theme;
}

export function applyStoredTheme(): Theme {
  const theme = getTheme();
  document.documentElement.dataset.theme = theme;
  return theme;
}

function safeDecode(value: string): string | null {
  try {
    return decodeURIComponent(value);
  } catch {
    return null;
  }
}

export type ListView = "cards" | "table";

export function getListView(): ListView {
  // Desktop-first: the scan table is the default; phones fall back to cards anyway.
  return readItem(VIEW_KEY) === "cards" ? "cards" : "table";
}

export function setListView(view: ListView): void {
  writeItem(VIEW_KEY, view);
}

export function getLang(): Lang {
  return readItem(LANG_KEY) === "en" ? "en" : "he";
}

export function setLang(lang: Lang): void {
  writeItem(LANG_KEY, lang);
}

export function getCurrency(): Currency {
  return readItem(CURRENCY_KEY) === "USD" ? "USD" : "ILS";
}

export function setCurrency(currency: Currency): void {
  writeItem(CURRENCY_KEY, currency);
}

/**
 * Eilat mode: every price on the site is the vendors' Eilat-store price, the
 * regular price becomes the small line under it. Site-wide like the currency;
 * read at render time, so callers never thread it through.
 */
export function getRegion(): Region {
  return readItem(REGION_KEY) === "eilat" ? "eilat" : "main";
}

export function setRegion(region: Region): void {
  writeItem(REGION_KEY, region);
}

/**
 * Draft build (slot id -> product ids), survives reloads; shared URLs
 * override it. Memory, storage, GPU and PSU slots can hold several parts
 * (repeated URL params, e.g. ?memory=a&memory=b); every other slot holds
 * at most one and replacing is the norm there.
 */
export type BuildMap = Record<string, string[]>;

export const MULTI_SLOTS: ReadonlySet<string> = new Set([
  "memory",
  "storage",
  "gpu",
  "psu",
  "extras",
]);

export function getStoredBuild(): BuildMap {
  try {
    const raw = readItem(BUILD_KEY);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        const out: BuildMap = {};
        for (const [key, value] of Object.entries(
          parsed as Record<string, unknown>
        )) {
          if (Array.isArray(value)) {
            const ids = value.filter(
              (v): v is string => typeof v === "string" && v.length > 0
            );
            if (ids.length > 0) out[key] = ids;
          } else if (typeof value === "string" && value) {
            // Migrate pre-multi entries stored as a bare id string.
            out[key] = [value];
          }
        }
        return out;
      }
    }
  } catch {
    // corrupt entry — start fresh
  }
  return {};
}

/**
 * A shared build (/list link or /build? URL) open in the builder. Viewing
 * it never writes the stored draft, so a slot pick started from it must
 * apply to it rather than to the draft. Cleared once a draft is written.
 */
let openSharedBuild: BuildMap | null = null;

/** Keep the source of a slot pick across reload and Back without publishing
 * a visitor's draft in a category URL or changing localStorage. */
export function syncPickContext(route: Route): void {
  const picking = route.view === "category" ? route.params.pick
    : route.view === "product" && pickParam();
  if (!picking) {
    openSharedBuild = null;
    return;
  }
  const prior = history.state?.pickBase;
  if (prior) openSharedBuild = prior;
  else if (openSharedBuild) history.replaceState({ pickBase: openSharedBuild }, "", location.href);
}

/** False when nothing was ever stored, or the browser's site data was cleared. */
export function hasStoredBuild(): boolean {
  return readItem(BUILD_KEY) !== null;
}

export function setStoredBuild(build: BuildMap): void {
  writeItem(BUILD_KEY, JSON.stringify(build));
  openSharedBuild = null;
}

export function setOpenSharedBuild(build: BuildMap | null): void {
  openSharedBuild = build;
}

/** The build a builder slot pick applies to: the open shared build, else the stored draft. */
export function getPickBaseBuild(): BuildMap {
  if (!openSharedBuild) return getStoredBuild();
  const copy: BuildMap = {};
  for (const [slot, ids] of Object.entries(openSharedBuild)) copy[slot] = [...ids];
  return copy;
}

/**
 * Append (multi slots) or replace (single slots). Multi slots allow the
 * same part twice on purpose (two identical M.2 drives); single slots
 * replace whatever was there.
 */
export function addToBuild(
  build: BuildMap,
  slotId: string,
  productId: string
): void {
  if (MULTI_SLOTS.has(slotId)) {
    build[slotId] = [...(build[slotId] ?? []), productId];
  } else {
    build[slotId] = [productId];
  }
}

/** Removes a single instance (so twin drives are removed one at a time). */
export function removeFromBuild(
  build: BuildMap,
  slotId: string,
  productId: string
): void {
  const list = [...(build[slotId] ?? [])];
  const at = list.indexOf(productId);
  if (at !== -1) list.splice(at, 1);
  if (list.length > 0) build[slotId] = list;
  else delete build[slotId];
}

export function buildItemCount(build: BuildMap): number {
  return Object.values(build).reduce((n, ids) => n + ids.length, 0);
}

export interface CategoryParams {
  q: string;
  sort: SortKey;
  stockOnly: boolean;
  filters: Record<string, string[]>;
  ranges: Record<string, { min: number | null; max: number | null }>;
  productId: string | null;

  /**
   * Builder slot id when this category page is being used as a part picker.
   * Example: /c/motherboard?pick=motherboard
   */
  pick: string | null;

  /** Opened from the compare page (?for=compare): "Add" picks parts to compare, not for the build. */
  compare: boolean;
}

export type Route =
  | { view: "home" }
  | { view: "categories"; compare: boolean }
  | { view: "notfound" }
  | { view: "privacy" }
  | { view: "terms" }
  | { view: "cookies" }
  | { view: "accessibility" }
  | { view: "compare"; ids: string[] }
  | { view: "saved" }
  | { view: "drops" }
  | { view: "popular" }
  | { view: "search"; q: string }
  | { view: "build"; shared: BuildMap | null; listId: string | null }
  | { view: "category"; category: string; params: CategoryParams }
  | { view: "product"; category: string; productId: string };

function defaultCategoryParams(): CategoryParams {
  return {
    q: "",
    sort: "price_asc",
    stockOnly: false,
    filters: {},
    ranges: {},
    productId: null,
    pick: null,
    compare: false,
  };
}

const VALID_SORTS: SortKey[] = [
  "price_asc",
  "price_desc",
  "vendors_desc",
  "name",
  "name_desc",
];

export function parseRoute(): Route {
  const path = location.pathname;
  const queryStr = location.search.replace(/^\?/, "");

  if (path === "/privacy" || path === "/privacy/") {
    return { view: "privacy" };
  }

  if (path === "/terms" || path === "/terms/") {
    return { view: "terms" };
  }

  if (path === "/cookies" || path === "/cookies/") {
    return { view: "cookies" };
  }

  if (path === "/accessibility" || path === "/accessibility/") {
    return { view: "accessibility" };
  }

  if (path === "/saved" || path === "/saved/") {
    return { view: "saved" };
  }

  if (path === "/drops" || path === "/drops/") {
    return { view: "drops" };
  }

  if (POPULAR_ENABLED && (path === "/popular" || path === "/popular/")) {
    return { view: "popular" };
  }

  if (path === "/search" || path === "/search/") {
    return { view: "search", q: new URLSearchParams(queryStr).get("q") ?? "" };
  }

  if (path === "/compare" || path === "/compare/") {
    // Product ids contain ":" and may contain anything else, so split on the
    // literal comma first and decode each id after.
    const raw = (queryStr).split("&").find((part) => part.startsWith("ids=")) ?? "";
    const ids = raw
      .slice(4)
      .split(",")
      .map((id) => {
        try {
          return decodeURIComponent(id);
        } catch {
          return id;
        }
      })
      .filter((id, i, all) => id !== "" && all.indexOf(id) === i);
    return { view: "compare", ids };
  }

  if (path === "/categories" || path === "/categories/") {
    return { view: "categories", compare: new URLSearchParams(queryStr).get("for") === "compare" };
  }

  if (path === "/build" || path === "/build/") {
    const search = new URLSearchParams(queryStr);
    const shared: BuildMap = {};

    // getAll keeps repeated params (?memory=a&memory=b) as multi picks.
    for (const key of new Set(search.keys())) {
      const ids = search.getAll(key).filter(Boolean);
      if (ids.length > 0) shared[key] = ids;
    }

    return {
      view: "build",
      shared: Object.keys(shared).length ? shared : null,
      listId: null,
    };
  }

  const productMatch = /^\/p\/([^/]+)\/([^/]+)/.exec(path);
  if (productMatch) {
    const rawCategory = safeDecode(productMatch[1]!);
    const productId = safeDecode(productMatch[2]!)?.replaceAll("~", ":") ?? null;
    if (rawCategory === null || productId === null) {
      return { view: "notfound" };
    }
    return {
      view: "product",
      category: LEGACY_COOLER_TYPE[rawCategory] ? "cpu_cooler" : rawCategory,
      productId,
    };
  }

  const match = /^\/c\/([^/]+)/.exec(path);
  if (!match) {
    const listMatch = /^\/list\/([^/]+)\/?$/.exec(path);
    if (listMatch) {
      let listId = listMatch[1];
      try {
        listId = decodeURIComponent(listId);
      } catch {
        // keep the raw segment; the resolver shows "unknown link" for it
      }
      return { view: "build", shared: null, listId };
    }
    // Anything we do not recognize gets the custom 404 page instead of
    // silently showing home.
    if (/^\/*$/.test(path) || path === "/index.html") return { view: "home" };
    return { view: "notfound" };
  }

  const rawCategory = safeDecode(match[1]!);
  if (rawCategory === null) {
    return { view: "notfound" };
  }
  // Air coolers and AIOs used to be two pages; old links land on the merged
  // CPU Cooling page with the matching type pre-selected.
  const legacyType = LEGACY_COOLER_TYPE[rawCategory];
  const category = legacyType ? "cpu_cooler" : rawCategory;
  const params = defaultCategoryParams();
  if (legacyType) params.filters.cooler_type = [legacyType];
  const search = new URLSearchParams(queryStr);

  params.q = search.get("q") ?? "";

  const sort = search.get("sort");
  if (sort && (VALID_SORTS as string[]).includes(sort)) {
    params.sort = sort as SortKey;
  }

  params.stockOnly = search.get("stock") === "1";
  params.productId = search.get("p");
  params.pick = search.get("pick");
  params.compare = !params.pick && search.get("for") === "compare";

  for (const [key, value] of search.entries()) {
    if (key.startsWith("f.")) {
      const attrKey = key.slice(2);
      params.filters[attrKey] = value.split("|").filter(Boolean);
    } else if (key.startsWith("r.")) {
      const attrKey = key.slice(2);
      const [minStr, maxStr] = value.split(",");
      // Full-string numeric parse: parseFloat would accept "12abc" as 12 and
      // "Infinity" as a bound. Junk bounds drop; an inverted pair swaps.
      const bound = (raw: string | undefined): number | null => {
        const text = (raw ?? "").trim();
        if (!text) return null;
        const value = Number(text);
        return Number.isFinite(value) ? value : null;
      };
      let min = bound(minStr);
      let max = bound(maxStr);
      if (min !== null && max !== null && min > max) [min, max] = [max, min];
      if (min !== null || max !== null) {
        params.ranges[attrKey] = { min, max };
      }
    }
  }

  return { view: "category", category, params };
}

export function categoriesPath(compare = false): string {
  return `/categories${compare ? "?for=compare" : ""}`;
}

const LEGACY_COOLER_TYPE: Record<string, string> = { aio: "Water", cooler_air: "Air" };

export function categoryPath(
  category: string,
  params: Partial<CategoryParams> = {}
): string {
  const merged: CategoryParams = {
    ...defaultCategoryParams(),
    ...params,
  };

  const search = new URLSearchParams();

  if (merged.q) search.set("q", merged.q);
  if (merged.sort !== "price_asc") search.set("sort", merged.sort);
  if (merged.stockOnly) search.set("stock", "1");
  if (merged.productId) search.set("p", merged.productId);
  if (merged.pick) search.set("pick", merged.pick);
  else if (merged.compare) search.set("for", "compare");

  for (const [key, values] of Object.entries(merged.filters)) {
    if (values.length > 0) search.set(`f.${key}`, values.join("|"));
  }

  for (const [key, range] of Object.entries(merged.ranges)) {
    const minStr = range.min !== null ? String(range.min) : "";
    const maxStr = range.max !== null ? String(range.max) : "";
    if (minStr || maxStr) search.set(`r.${key}`, `${minStr},${maxStr}`);
  }

  const query = search.toString();
  return `/c/${encodeURIComponent(category)}${query ? `?${query}` : ""}`;
}

/**
 * Shareable per-product page: /p/<category>/<productId>, with "~" for the ":"
 * of an id. Ids never contain "~", and a ":" would need escaping in the address
 * and cannot be in a file name on Windows (each page is a file, see staticPages.ts).
 */
export function productPath(category: string, productId: string): string {
  return `/p/${encodeURIComponent(category)}/${encodeURIComponent(productId.replaceAll(":", "~"))}`;
}

/**
 * Full shareable build URL (/build?...), generated in the browser. Existing
 * full links still work, and visitors can create a short /list/<id> link instead.
 */
export function buildPath(build: BuildMap): string {
  const search = new URLSearchParams();

  for (const [slot, ids] of Object.entries(build)) {
    for (const id of ids) {
      if (id) search.append(slot, id);
    }
  }

  const query = search.toString();
  return `/build${query ? `?${query}` : ""}`;
}

/** Side-by-side comparison: /compare?ids=a,b,c (ids percent-encoded, comma-joined). */
export function comparePath(ids: string[]): string {
  return `/compare?ids=${ids.map(encodeURIComponent).join(",")}`;
}

export function savedPath(): string {
  return "/saved";
}

export function dropsPath(): string {
  return "/drops";
}

export function popularPath(): string {
  return "/popular";
}

/** Full search results: /search?q=<query>. */
export function searchPath(query: string): string {
  return `/search?q=${encodeURIComponent(query)}`;
}

export function homePath(): string {
  return "/";
}

export function privacyPath(): string {
  return "/privacy";
}

export function termsPath(): string {
  return "/terms";
}

export function cookiesPath(): string {
  return "/cookies";
}

export function accessibilityPath(): string {
  return "/accessibility";
}

/** Fired on `window` after every in-app navigation, including Back and Forward. */
export const ROUTE_CHANGE = "mifrat:route";

/** Real navigation: adds a history entry. */
export function navigate(path: string): void {
  if (path === location.pathname + location.search) return;
  history.pushState(null, "", path);
  window.dispatchEvent(new Event(ROUTE_CHANGE));
}

/** Navigation that replaces the current address, so Back does not return to it. */
export function redirect(path: string): void {
  history.replaceState(null, "", path);
  window.dispatchEvent(new Event(ROUTE_CHANGE));
}

/**
In-page state changes: updates address bar without adding history entry.
Does NOT fire ROUTE_CHANGE — callers re-render locally.
*/
export function replaceRoute(path: string): void {
  history.replaceState(path.startsWith("/c/") ? history.state : null, "", path);
}

/** The builder slot a category or product page was opened for. */
export function pickParam(): string | null {
  return new URLSearchParams(location.search).get("pick");
}

/**
 * Until 2027-01 every page lived behind "#/", which search engines ignore.
 * Those links are in shared builds, chats and bookmarks, so they keep working:
 * "/#/p/cpu/mpn%3Acpu%3Ax" becomes "/p/cpu/mpn~cpu~x". The part before the "#"
 * (a /list/<id> page) never counted and is dropped. Returns whether it changed.
 */
export function adoptLegacyHash(): boolean {
  if (!location.hash.startsWith("#/")) return false;
  const [path, ...query] = location.hash.slice(1).split("?");
  const clean = path!.replace(/^\/+/, "/");
  const page = clean.startsWith("/p/") ? clean.replace(/%3A|:/gi, "~") : clean;
  history.replaceState(history.state, "", page + (query.length > 0 ? `?${query.join("?")}` : ""));
  return true;
}
