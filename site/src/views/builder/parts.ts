import { loadCategory, resolveProductAlias } from "../../api";
import { BUILD_SLOTS, knownPartWattage } from "../../build";
import { formatPrice } from "../../format";
import { t, vendorLabel } from "../../i18n";
import { bestRegionOffer, eilatMissingPriceLabel, regionPrice } from "../../offers";
import {
  appUrl,
  buildHash,
  exitListRoute,
  getRegion,
  getStoredBuild,
  hasStoredBuild,
  MULTI_SLOTS,
  onListPath,
  productHash,
  replaceRoute,
  setStoredBuild,
  type BuildMap,
} from "../../state";
import type { Currency, Lang, Product, Region } from "../../types";
import { buildKey } from "../../savedBuilds";
import { rememberedPartName, rememberPartNames } from "../../partNames";
import { displayName } from "../../utils";

/** Everything one builder page needs. Built once in index.ts, passed explicitly. */
export interface BuilderCtx {
  container: HTMLElement;
  lang: Lang;
  currency: Currency;
  /** Draft: slot id -> product ids. Mutated in place, persisted after each change. */
  build: BuildMap;
  /** Resolved products per slot, in build order. */
  parts: Map<string, Product[]>;
  /** Set while the page was opened from a /list/<id> link; cleared by the first edit. */
  activeListId: string | null;
  /**
   * True when `build` is the visitor's stored draft. A shared build (list
   * link, #/build? URL) is only viewed: storage stays untouched until the
   * first edit, which makes it theirs.
   */
  ownDraft: boolean;
}

/**
 * Normalises an incoming build (shared URL, list link or stored draft) to the
 * valid slots: single slots keep one entry, multi slots preserve quantities.
 */
export function cleanBuild(source: BuildMap): BuildMap {
  const validSlots = new Set(BUILD_SLOTS.map((slot) => slot.id));
  const build: BuildMap = {};
  for (const [slotId, productIds] of Object.entries(source)) {
    if (!validSlots.has(slotId)) continue;
    const ids = productIds.filter(Boolean);
    if (ids.length > 0) build[slotId] = MULTI_SLOTS.has(slotId) ? ids : [ids[0]];
  }
  return build;
}

/**
 * Find one build id in the slot's categories, following the retired-id alias
 * map (§3.6) once when the raw id is no longer in the catalog.
 */
export async function findProduct(
  categories: readonly string[],
  productId: string
): Promise<Product | undefined> {
  const search = async (id: string): Promise<Product | undefined> => {
    for (const category of categories) {
      const match = (await loadCategory(category)).find((p) => p.id === id);
      if (match) return match;
    }
    return undefined;
  };
  const direct = await search(productId);
  if (direct) return direct;
  const successor = await resolveProductAlias(productId, true);
  return successor ? search(successor) : undefined;
}

function replaceBuild(target: BuildMap, next: BuildMap): void {
  for (const key of Object.keys(target)) delete target[key];
  Object.assign(target, next);
}

/** Brings `ctx.build` up to the stored draft, which another tab may have changed. True when it differed. */
export function takeNewerDraft(ctx: BuilderCtx, known = buildKey(ctx.build)): boolean {
  if (!ctx.ownDraft || !hasStoredBuild()) return false;
  const stored = cleanBuild(getStoredBuild());
  if (buildKey(stored) === known) return false;
  replaceBuild(ctx.build, stored);
  return true;
}

/** Resolve aliases and retain unavailable ids so an expiring source cannot erase saved selections. */
export async function refreshParts(ctx: BuilderCtx): Promise<void> {
  const asked = buildKey(ctx.build);
  const next = new Map<string, Product[]>();
  const pruned: BuildMap = {};
  await Promise.all(
    BUILD_SLOTS.map(async (slot) => {
      const found: Product[] = [];
      for (const productId of ctx.build[slot.id] ?? []) {
        const match = await findProduct(slot.categories, productId);
        if (match) found.push(match);
        else found.push({ unavailable: true, id: productId, name: rememberedPartName(productId) ?? "",
          category: slot.categories[0], brand: null, model: null, vendor_count: 0,
          min_price: null, in_stock: false, offers: [] });
      }
      if (found.length > 0) {
        next.set(slot.id, found);
        pruned[slot.id] = found.map((p) => p.id);
      }
    })
  );
  rememberPartNames([...next.values()].flat().filter((p) => !p.unavailable).map((p) => [p.id, displayName(p)]));
  // The visitor left while the parts loaded: storage and the address are not ours now.
  if (!ctx.container.isConnected) return;
  // The draft changed meanwhile (another tab, or a second edit here): show
  // the newer one instead of writing the old one over it.
  if (takeNewerDraft(ctx, asked)) return refreshParts(ctx);
  replaceBuild(ctx.build, pruned);
  ctx.parts = next;
  if (ctx.ownDraft) persist(ctx);
}

/**
 * Saves the draft and syncs the address bar (leaving a /list path on first
 * edit). Edits call it directly, which makes a viewed shared build the
 * visitor's own.
 */
export function persist(ctx: BuilderCtx): void {
  setStoredBuild(ctx.build);
  ctx.ownDraft = true;
  if (ctx.activeListId || onListPath()) {
    exitListRoute(buildHash(ctx.build));
    ctx.activeListId = null;
  } else {
    replaceRoute(buildHash(ctx.build));
  }
}

/** Representative per slot for labels and single-part checks. */
export function firstPicks(ctx: BuilderCtx): Record<string, Product> {
  const out: Record<string, Product> = {};
  for (const [slotId, list] of ctx.parts) if (list[0] && !list[0].unavailable) out[slotId] = list[0];
  return out;
}

export function buildWatts(ctx: BuilderCtx): number {
  let watts = 0;
  for (const [slotId, list] of ctx.parts) for (const p of list) if (!p.unavailable) watts += knownPartWattage(slotId, p);
  return watts;
}

export function buildPricing(ctx: BuilderCtx, region: Region = getRegion()) {
  let total = 0;
  let missing = 0;
  let priced = 0;
  for (const list of ctx.parts.values()) {
    for (const part of list) {
      const price = regionPrice(part, region);
      if (price === null) {
        missing++;
      } else {
        total += price;
        priced++;
      }
    }
  }
  // A part with no price in the active region (incl. an Eilat-only part in
  // main mode) makes the sum a subtotal, never a full total.
  return { total, incomplete: missing > 0, priced };
}

/** Plain-text / markdown export of the current parts list, ending with the build's `link` when there is one. */
export function exportLines(ctx: BuilderCtx, mode: "markdown" | "text", link = ""): string {
  const { lang, currency } = ctx;
  const origin = appUrl();
  const region = getRegion();
  const pricing = buildPricing(ctx);
  const total = pricing.incomplete && pricing.priced === 0 ? "—" : formatPrice(pricing.total, currency, lang);
  const totalLabel = t(
    lang,
    pricing.incomplete ? (region === "eilat" ? "eilatSubtotal" : "subtotal") : "totalLabel"
  );
  const lines: string[] =
    mode === "markdown"
      ? [`${t(lang, "componentHeading")}|${t(lang, "markdownItem")}|${t(lang, "priceHeading")}`, ":----|:----|:----"]
      : [];
  for (const slot of BUILD_SLOTS) {
    for (const product of ctx.parts.get(slot.id) ?? []) {
      if (product.unavailable) {
        const unavailable = [product.name, t(lang, "partUnavailable")].filter(Boolean).join(" - ");
        lines.push(mode === "markdown" ? `**${slot.label[lang]}** | ${unavailable} | —` : `${slot.label[lang]}: ${unavailable}`);
        continue;
      }
      const price = regionPrice(product, region);
      const priceText = price === null ? t(lang, region === "eilat" ? eilatMissingPriceLabel(product) : "notListed") : formatPrice(price, currency, lang);
      const offer = bestRegionOffer(product, region);
      const condition = offer?.bundle_only ? " (" + t(lang, "bundleOnlyCta") + ")" : "";
      const where = offer ? ` @ ${vendorLabel(offer.vendor)}` : "";
      if (mode === "markdown") {
        const url = origin + productHash(product.category, product.id);
        lines.push(`**${slot.label[lang]}** | [${displayName(product)}](${url}) | ${priceText}${condition}${where}`);
      } else {
        lines.push(`${slot.label[lang]}: ${displayName(product)} - ${priceText}${condition}${where}`);
      }
    }
  }
  lines.push(
    mode === "markdown"
      ? ` | **${totalLabel}** | **${total}**`
      : `${totalLabel} ${total}`
  );
  if (link) lines.push("", link);
  return lines.join("\n");
}
