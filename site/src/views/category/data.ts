import { loadCategory, loadIndex, resolveProductAlias } from "../../api";
import { BUILD_SLOTS, isProductCompatibleWithBuild, type BuildSlot } from "../../build";
import {
  filterableSpecs,
  formatSpecValue,
  isNumericSpec,
  specFieldMap,
  specFields,
  specValue,
} from "../../specs";
import type { BuildMap, CategoryParams, ListView } from "../../state";
import type { PriceSignal } from "../../signals";
import type { Currency, Lang, Product, SortKey } from "../../types";
import { normSearch, searchScore, searchTokens, skuOf } from "../../utils";
import { regionInStock, regionMinPrice, regionOffers } from "../../offers";
import { getRegion } from "../../state";
import { facetFor, facetsFor, normalizeOption, optionComparator, replacedFields } from "./facets";

export const PAGE_SIZE = 60;

export type OptionCounts = Array<[string, number]>;
export type Range = { min: number; max: number };

/** Everything one category page needs. Built once in index.ts, passed explicitly. */
export interface CategoryCtx {
  container: HTMLElement;
  lang: Lang;
  currency: Currency;
  category: string;
  params: CategoryParams;
  /** The unfiltered category, so clearing compatibility restores every option. */
  products: Product[];
  byId: Map<string, Product>;
  pickSlot: BuildSlot | null;
  hiddenIncompatible: number;
  storedBuild: BuildMap;
  build: LoadedBuild;
  targetSlotId: string | null;
  compatOn: boolean;
  /** Filter keys the compat logic applied itself (removed when toggled off). */
  compatAutoKeys: Set<string>;
  query: string;
  sortTouched: boolean;
  view: ListView;
  /** Extra batches revealed by scrolling (rows shown = (page + 1) * PAGE_SIZE). */
  page: number;
  filterable: Map<string, OptionCounts>;
  ranges: Map<string, Range>;
  columns: string[];
  /** Price-drop signals by product id; filled once the history file arrives. */
  signals: Map<string, PriceSignal>;
}

/** Callbacks the view modules use to ask index.ts to re-render. */
export interface CategoryActions {
  /** Filters/query/sort changed: sync the URL, refresh rail states, redraw the list. */
  update(): void;
  /** Redraw the list only (view toggle, infinite scroll). */
  redrawList(): void;
  /** Rebuild the rail markup (compat toggled, filters cleared). */
  rebuildRail(): void;
  openSheet(open: boolean): void;
}

// ---- spec text ------------------------------------------------------------

/**
 * Canonical (lang-independent) text of one typed spec value: the filter key
 * and checkbox value, so URL params, strict equality and labels agree.
 */
export function canonicalSpecText(product: Product, field: string): string {
  return formatSpecValue(specValue(product, field), "en");
}

const listFieldMemo = new Map<string, Set<string>>();

/** List-valued fields filter per element ("AM4", not the 40 whole combinations). */
export function listFieldsFor(category: string): Set<string> {
  let set = listFieldMemo.get(category);
  if (!set) {
    set = new Set(
      specFields(category)
        .filter((field) => field.type === "list_str")
        .map((field) => field.name)
    );
    listFieldMemo.set(category, set);
  }
  return set;
}

/** Filter option values one product contributes for a field. */
export function specOptionValues(product: Product, field: string, list: boolean): string[] {
  if (list) {
    const value = specValue(product, field);
    if (Array.isArray(value)) return value.map((item) => String(item)).filter(Boolean);
  }
  const text = canonicalSpecText(product, field);
  return text ? [text] : [];
}

/**
 * Option values one product contributes for any rail key: store, derived
 * filter or spec field. Spellings are folded here (facets.ts), so the counts,
 * the URL and the matching all see one value per meaning.
 */
export function optionValues(product: Product, key: string, category: string): string[] {
  // Stores that sell it in the active region (Eilat mode: only Eilat sellers).
  if (key === "vendor") return [...new Set(regionOffers(product, getRegion()).map((o) => o.vendor))];
  const facet = facetFor(category, key);
  if (facet) return facet.values(product);
  const raw = specOptionValues(product, key, listFieldsFor(category).has(key));
  return [...new Set(raw.flatMap((value) => normalizeOption(category, key, value, product)))];
}

// ---- filter universe ---------------------------------------------------------

/**
 * Whole-number fields with this many values or fewer are checkboxes ("8 GB,
 * 16 GB, 32 GB"), as PCPartPicker lists memory sizes. Wider ones stay sliders.
 */
const DISCRETE_MAX = 12;

const filterableCache = new WeakMap<Product[], Map<string, OptionCounts>>();

/** Every checkbox group the rail can show, with per-value product counts. */
export function computeFilterable(products: Product[], category: string): Map<string, OptionCounts> {
  const cached = filterableCache.get(products);
  if (cached) return cached;

  const fields = specFieldMap(category);
  const replaced = replacedFields(category);
  const keys = [
    "vendor",
    ...facetsFor(category).map((facet) => facet.key),
    ...filterableSpecs(category).filter((field) => !replaced.has(field)),
  ];
  const counts = new Map<string, Map<string, number>>(keys.map((key) => [key, new Map()]));

  for (const p of products) {
    for (const key of keys) {
      const values = counts.get(key)!;
      for (const value of optionValues(p, key, category)) values.set(value, (values.get(value) ?? 0) + 1);
    }
  }

  const out = new Map<string, OptionCounts>();
  for (const [key, values] of counts) {
    const field = fields.get(key);
    if (isNumericSpec(field) && (field?.type !== "int" || values.size > DISCRETE_MAX)) continue;
    // Long lists collapse behind "show more"; the cap only stops runaway
    // free-text keys.
    const max = key === "vendor" ? 30 : 70;
    if (values.size < 2 || values.size > max) continue;
    // Stores stay most-listings-first; every other list is in a fixed,
    // PCPartPicker-style order so one line-up's options sit together.
    const entries = Array.from(values.entries());
    if (key === "vendor") entries.sort((a, b) => b[1] - a[1]);
    else {
      const compare = optionComparator(category, key, field?.type);
      entries.sort((a, b) => compare(a[0], b[0]));
    }
    out.set(key, entries);
  }
  filterableCache.set(products, out);
  return out;
}

/** Slider bounds for numeric fields that are not already checkbox groups. */
export function computeRanges(
  products: Product[],
  category: string,
  filterable: Map<string, OptionCounts> = new Map()
): Map<string, Range> {
  const fields = specFieldMap(category);
  const replaced = replacedFields(category);
  const numeric = filterableSpecs(category).filter(
    (field) => isNumericSpec(fields.get(field)) && !filterable.has(field) && !replaced.has(field)
  );
  const ranges = new Map<string, Range>();
  const widen = (key: string, value: number): void => {
    const range = ranges.get(key) ?? { min: Infinity, max: -Infinity };
    range.min = Math.min(range.min, value);
    range.max = Math.max(range.max, value);
    ranges.set(key, range);
  };
  for (const p of products) {
    for (const field of numeric) {
      const value = specValue(p, field);
      if (typeof value === "number" && Number.isFinite(value)) widen(field, value);
    }
    const price = regionMinPrice(p, getRegion());
    if (price !== null) widen("price", price);
  }
  for (const [key, range] of ranges) {
    if (range.min === Infinity || range.max === -Infinity) ranges.delete(key);
  }
  return ranges;
}

// ---- filtering / sorting --------------------------------------------------------

function productSearchHay(p: Product): {
  haystack: string;
  name: string;
  brand: string;
  category: string;
} {
  const partNumbers = specValue(p, "part_numbers");
  const mpn = Array.isArray(partNumbers) ? partNumbers.join(" ") : "";
  return {
    haystack: normSearch(`${p.name} ${p.brand ?? ""} ${p.model ?? ""} ${skuOf(p)} ${mpn}`),
    name: normSearch(p.name),
    brand: normSearch(p.brand ?? ""),
    category: "",
  };
}

function numericValue(p: Product, field: string): number | null {
  if (field === "price") return regionMinPrice(p, getRegion());
  const value = specValue(p, field);
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function applyFilters(products: Product[], params: CategoryParams, query: string): Product[] {
  const tokens = searchTokens(query);
  const category = products[0]?.category ?? "";
  const listFields = listFieldsFor(category);

  const region = getRegion();
  return products.filter((p) => {
    const vendors = params.filters.vendor;
    if (vendors?.length && params.stockOnly &&
        !regionOffers(p, region).some((o) => vendors.includes(o.vendor) && o.in_stock && (region === "main" || o.price !== null))) return false;
    if (params.stockOnly && !(region === "main" ? p.in_stock : regionInStock(p, region))) return false;
    if (tokens.length > 0 && searchScore(tokens, productSearchHay(p)) < 0) return false;

    for (const [key, values] of Object.entries(params.filters)) {
      if (values.length === 0) continue;
      if (optionValues(p, key, category).some((v) => values.includes(v))) continue;
      if (key === "vendor" || facetFor(category, key)) return false;
      // Links saved before spellings were folded carry the raw value.
      const text = canonicalSpecText(p, key);
      if (text && values.includes(text)) continue;
      const own = listFields.has(key)
        ? specOptionValues(p, key, true)
        : text
          ? text.split(", ")
          : [];
      if (!values.some((v) => own.includes(v))) return false;
    }

    for (const [key, range] of Object.entries(params.ranges)) {
      const value = numericValue(p, key);
      if (value === null) return false;
      if (range.min !== null && value < range.min) return false;
      if (range.max !== null && value > range.max) return false;
    }
    return true;
  });
}

function sortProducts(products: Product[], sort: SortKey, query = ""): Product[] {
  const arr = [...products];
  // Unknown prices sort last in both directions (in Eilat mode: not sold there).
  // Comparing the Infinity sentinel directly would put unknowns FIRST when
  // descending, so unknowns are split out before the numeric comparison.
  const region = getRegion();
  const byPrice = (dir: 1 | -1) => (a: Product, b: Product): number => {
    const pa = regionMinPrice(a, region);
    const pb = regionMinPrice(b, region);
    if (pa === null || pb === null) return pa === pb ? 0 : pa === null ? 1 : -1;
    return dir * (pa - pb);
  };
  const ascPrice = byPrice(1);

  switch (sort) {
    case "relevance": {
      const tokens = searchTokens(query);
      if (tokens.length === 0) {
        arr.sort(ascPrice);
        break;
      }
      const scores = new Map(arr.map((p) => [p, searchScore(tokens, productSearchHay(p))]));
      arr.sort((a, b) => (scores.get(b) ?? 0) - (scores.get(a) ?? 0) || ascPrice(a, b));
      break;
    }
    case "price_asc":
      arr.sort(ascPrice);
      break;
    case "price_desc":
      arr.sort(byPrice(-1));
      break;
    case "vendors_desc": {
      const counts = new Map(arr.map((p) => [p, new Set(regionOffers(p, region).map((o) => o.vendor)).size]));
      arr.sort((a, b) => counts.get(b)! - counts.get(a)! || ascPrice(a, b));
      break;
    }
    case "name":
      arr.sort((a, b) => a.name.localeCompare(b.name, "en", { numeric: true }));
      break;
    case "name_desc":
      arr.sort((a, b) => b.name.localeCompare(a.name, "en", { numeric: true }));
      break;
  }
  return arr;
}

export function currentList(ctx: CategoryCtx): Product[] {
  const filtered = applyFilters(ctx.products, ctx.params, ctx.query);
  const slot = ctx.targetSlotId;
  const visible = ctx.compatOn && slot
    ? filtered.filter((p) => isProductCompatibleWithBuild(p, slot, ctx.build.first, ctx.build.items))
    : filtered;
  return sortProducts(visible, ctx.params.sort, ctx.query);
}

// ---- current build ------------------------------------------------------------

interface LoadedBuild {
  /** First picked product per slot (compatibility checks + wattage). */
  first: Record<string, Product>;
  /** Every picked product (totals). */
  items: Array<{ slotId: string; product: Product }>;
}

/**
 * Resolves the stored draft to products: each id's category comes from
 * index.json, then only those category files are fetched (cached). Ids that
 * no longer resolve simply drop out.
 */
export async function loadBuildParts(build: BuildMap): Promise<LoadedBuild> {
  const first: Record<string, Product> = {};
  const items: LoadedBuild["items"] = [];
  const wanted: Array<{ slotId: string; productId: string }> = [];
  for (const slot of BUILD_SLOTS) {
    for (const productId of build[slot.id] ?? []) wanted.push({ slotId: slot.id, productId });
  }
  if (wanted.length === 0) return { first, items };

  let catOf: Map<string, string>;
  try {
    catOf = new Map((await loadIndex()).map((row) => [row[0], row[1]]));
  } catch {
    return { first, items };
  }
  const byCategory = new Map<string, typeof wanted>();
  for (const w of wanted) {
    if (!catOf.has(w.productId)) w.productId = await resolveProductAlias(w.productId) ?? w.productId;
    const category = catOf.get(w.productId);
    if (!category) continue;
    byCategory.set(category, [...(byCategory.get(category) ?? []), w]);
  }
  await Promise.all(
    [...byCategory].map(async ([category, list]) => {
      let products: Product[];
      try {
        products = await loadCategory(category);
      } catch {
        return;
      }
      for (const w of list) {
        const product = products.find((p) => p.id === w.productId);
        if (!product) continue;
        items.push({ slotId: w.slotId, product });
        if (!first[w.slotId]) first[w.slotId] = product;
      }
    })
  );
  return { first, items };
}
