import { isProductCompatibleWithBuild, slotForCategory } from "../../build";
import { attributeLabel, showingText, t, vendorLabel, vendorsCount } from "../../i18n";
import { icon } from "../../icons";
import { bestRegionOffer, eilatMissingPriceLabel, eilatPrice, eilatStock, isEilatOnly, regionMinPrice, regionOffers, sortOffers } from "../../offers";
import { addToBuild, buildPath, categoriesPath, getRegion, getStoredBuild, productPath, setStoredBuild, type ListView } from "../../state";
import { clearAllFilters } from "./filters";
import type { Product, Region, SortKey } from "../../types";
import { displayName, safeUrl } from "../../utils";
import { button } from "../../ui/button";
import { compareAddButton, compareCheck, saveButton, syncPickControls } from "../../ui/pick";
import { signalBadges } from "../../ui/signal";
import { chip } from "../../ui/chip";
import { dealChip, wasPrice } from "../../ui/deal";
import { emptyBox } from "../../ui/emptyBox";
import { html, mount, type Html } from "../../ui/html";
import { altPriceLine, eilatPriceCell, notInEilatLine, priceCell, positivePrice, stalePriceTag } from "../../ui/price";
import { specCell } from "../../ui/spec";
import { bindThumbs, initialsOf, thumb } from "../../ui/thumb";
import { specValue } from "../../specs";
import { chipText } from "./columns";
import { PAGE_SIZE, type CategoryActions, type CategoryCtx } from "./data";
import { vendorDots, vendorKey } from "../../ui/vendor";
import { addPickedPart } from "./picker";

/** "N stores" with a popover listing every offer, cheapest first. */
function storesMarkup(ctx: CategoryCtx, p: Product, popover = true): Html {
  const { lang, currency } = ctx;
  const offers = regionOffers(p, getRegion());
  const originalOf = new Map(p.offers.map((o) => [`${o.vendor}|${o.url}`, o]));
  const count = new Set(offers.map((o) => vendorKey(o.vendor))).size;
  if (!popover || offers.length <= 1) return html`<span class="row__stores">${vendorsCount(lang, count)}</span>`;
  return html`<details class="stores">
    <summary>${vendorsCount(lang, count)}</summary>
    <ul class="stores__pop">
      ${sortOffers(offers).map((o) => {
        const url = safeUrl(o.url);
        const name = vendorLabel(o.vendor);
        const original = originalOf.get(`${o.vendor}|${o.url}`);
        return html`<li class="${o.in_stock ? "" : "is-out"}">
          ${url ? html`<a href="${url}" target="_blank" rel="noopener noreferrer">${name}${icon("external", 12)}</a>` : html`<span>${name}</span>`}
          <span>${wasPrice(o, currency, lang)}${priceCell(o.price, currency, lang)}${positivePrice(o.price) !== null ? html`${dealChip(o, currency, lang, { alignEnd: true })} ${stalePriceTag(o.stale, lang)}` : ""}${original ? altPriceLine(original.price, original.eilat_price, original.eilat_only === true, getRegion(), currency, lang) : ""}</span>
        </li>`;
      })}
    </ul>
  </details>`;
}

/** "+ Add" for a list row (to the comparison while picking parts to compare, else to the build); red with a tooltip when the part conflicts with the current build. */
function actionMarkup(ctx: CategoryCtx, p: Product): Html {
  const { lang } = ctx;
  if (ctx.params.compare) return compareAddButton(p, lang);
  const slotId = ctx.pickSlot?.id ?? slotForCategory(p.category)?.id;
  if (!slotId) return html``;
  // With the compatibility filter on, conflicting parts are not listed at all.
  const conflict = !ctx.compatOn && ctx.build.items.length > 0 &&
    !isProductCompatibleWithBuild(p, slotId, ctx.build.first, ctx.build.items);
  const label = t(lang, "quickAdd");
  const warning = t(lang, "addConflict");
  return button({
    label: conflict ? html`${label}<span class="add-btn__tip" aria-hidden="true">${warning}</span>` : label,
    icon: icon(conflict ? "alert" : "plus", 15),
    size: "sm",
    className: conflict ? "add-btn add-btn--warn" : "add-btn",
    data: ctx.pickSlot ? { pickadd: p.id } : { quickadd: p.id },
    ariaLabel: `${label}: ${displayName(p)}${conflict ? `. ${warning}` : ""}`,
  });
}

/** Heart on every row (not while picking a build part). */
function toolsMarkup(ctx: CategoryCtx, p: Product): Html {
  if (ctx.pickSlot) return html``;
  return saveButton(p, ctx.lang);
}

/** Bare compare checkbox for the table's first column. */
function compareCell(ctx: CategoryCtx, p: Product): Html {
  if (ctx.pickSlot) return html``;
  return compareCheck(p, ctx.lang, true);
}

function titleMarkup(p: Product, href: string): Html {
  return html`<a class="row__title" href="${href}" dir="auto">${displayName(p)}</a>`;
}

/** Stores that list the part, cheapest first, one entry per store. */
function vendorsOf(p: Product, region: Region): string[] {
  const seen = new Map<string, string>();
  for (const o of sortOffers(regionOffers(p, region)))
    if (!seen.has(vendorKey(o.vendor))) seen.set(vendorKey(o.vendor), o.vendor);
  return [...seen.values()];
}

function priceBlock(ctx: CategoryCtx, p: Product, region: Region, view: ListView): Html {
  const { lang, currency } = ctx;
  const offer = bestRegionOffer(p, region);
  const price = regionMinPrice(p, region);
  const inStock = region === "main" ? p.in_stock : eilatStock(p);
  const showAlt = view === "cards" || region === "eilat";
  return html`<span class="row__price">
    ${priceCell(price, currency, lang, view === "cards" ? "lg" : "md")}
    ${offer && price !== null ? html`<span class="row__from">${t(lang, "atVendor")} ${vendorLabel(offer.vendor)}</span>` : ""}
    ${price !== null ? stalePriceTag(offer?.stale, lang) : ""}
    ${price !== null ? dealChip(offer, currency, lang, { alignEnd: true }) : ""}
    ${region === "eilat" && price === null
      ? notInEilatLine(p.min_price, currency, lang, eilatMissingPriceLabel(p))
      : showAlt ? altPriceLine(p.min_price, eilatPrice(p), isEilatOnly(p), region, currency, lang) : ""}
    ${inStock === true || price === null ? "" : html`<span class="row__out">${t(lang, inStock === null ? "eilatStockUnknown" : "outOfStock")}</span>`}
    ${region === "main" ? signalBadges(ctx.signals.get(p.id), lang) : ""}
  </span>`;
}

function cardRow(ctx: CategoryCtx, p: Product): Html {
  const { lang } = ctx;
  const href = productPath(ctx.category, p.id) + (ctx.pickSlot ? "?pick=" + ctx.pickSlot.id : "");
  const name = displayName(p);
  const chips = ctx.columns.map((f) => chipText(p, f, lang)).filter(Boolean);
  return html`<article class="row${p.in_stock ? "" : " is-out"}" data-id="${p.id}">
    <a class="row__thumb" href="${href}" tabindex="-1" aria-hidden="true">${thumb(p.thumb ?? p.image, initialsOf(p.brand, p.name), "md")}</a>
    <div class="row__main">
      <div>${titleMarkup(p, href)}</div>
      ${p.brand ? html`<span class="row__brand">${p.brand}</span>` : ""}
      ${chips.length > 0 ? html`<ul class="chip-list row__chips">${chips.map((c) => html`<li>${chip(c)}</li>`)}</ul>` : ""}
    </div>
    <div class="row__buy">
      ${priceBlock(ctx, p, getRegion(), "cards")}
      ${storesMarkup(ctx, p)}
    </div>
    <div class="row__action" aria-label="${name}">${actionMarkup(ctx, p)}<div class="row__tools">${ctx.pickSlot ? "" : compareCheck(p, lang)}${toolsMarkup(ctx, p)}</div></div>
  </article>`;
}

function sortHeader(ctx: CategoryCtx, label: string, asc: SortKey, desc: SortKey, className = ""): Html {
  const active = ctx.params.sort === asc ? "ascending" : ctx.params.sort === desc ? "descending" : "none";
  const next = ctx.params.sort === asc ? desc : asc;
  const arrow = active === "ascending" ? "▴" : active === "descending" ? "▾" : "";
  return html`<th scope="col" class="${className}" aria-sort="${active}"><button type="button" class="th-sort${active !== "none" ? " is-active" : ""}" data-sort="${next}" title="${t(ctx.lang, "sortLabel")}">${label}<span aria-hidden="true">${arrow}</span></button></th>`;
}

function tableRow(ctx: CategoryCtx, p: Product, region: Region): Html {
  const { lang, currency } = ctx;
  const href = productPath(ctx.category, p.id) + (ctx.pickSlot ? "?pick=" + ctx.pickSlot.id : "");
  const eilatOffer = region === "main" ? bestRegionOffer(p, "eilat") : null;
  return html`<tr class="list-row${p.in_stock ? "" : " is-out"}" data-id="${p.id}">
    ${ctx.pickSlot ? "" : html`<td class="col-cmp">${compareCell(ctx, p)}</td>`}
    <td class="col-name"><div class="col-name__in"><a class="col-name__thumb" href="${href}" tabindex="-1" aria-hidden="true">${thumb(p.thumb ?? p.image, initialsOf(p.brand, p.name), "sm")}</a><span class="col-name__text">${titleMarkup(p, href)}${p.brand ? html`<span class="row__brand">${p.brand}</span>` : ""}</span></div></td>
    <td class="col-price">${priceBlock(ctx, p, region, "table")}</td>
    ${region === "main" ? html`<td class="col-price col-eilat-price">${eilatPriceCell(eilatOffer?.price ?? p.eilat_min_price, currency, lang, { only: isEilatOnly(p), stale: eilatOffer?.stale })}</td>` : ""}
    ${ctx.columns.map((f, i) => html`<td class="col-spec col-spec--${i + 1}">${specCell(specValue(p, f), lang)}</td>`)}
    <td class="col-stores">${vendorDots(vendorsOf(p, region))}</td>
    <td class="col-action"><div class="col-action__in">${actionMarkup(ctx, p)}${toolsMarkup(ctx, p)}</div></td>
  </tr>`;
}

function tableMarkup(ctx: CategoryCtx, rows: Product[]): Html {
  const { lang } = ctx;
  const region = getRegion();
  const mainPriceHeading = t(lang, region === "main" ? "regularPriceHeading" : "eilatPriceHeading");
  return html`<div class="table-wrap"><table class="table list-table">
    <thead><tr>
      ${ctx.pickSlot ? "" : html`<th scope="col" class="col-cmp"><span class="visually-hidden">${t(lang, "compareAction")}</span></th>`}
      ${sortHeader(ctx, t(lang, "nameHeading"), "name", "name_desc")}
      ${sortHeader(ctx, mainPriceHeading, "price_asc", "price_desc", "col-price")}
      ${region === "main" ? html`<th scope="col" class="col-price col-eilat-price" title="${t(lang, "eilatNote")}">${t(lang, "eilatPriceHeading")}</th>` : ""}
      ${ctx.columns.map((f, i) => html`<th scope="col" class="col-spec col-spec--${i + 1}" title="${attributeLabel(f, lang, ctx.category)}">${attributeLabel(f, lang, ctx.category)}</th>`)}
      ${sortHeader(ctx, t(lang, "storesHeading"), "vendors_desc", "vendors_desc")}
      <th scope="col"><span class="visually-hidden">${t(lang, "buyHeaderLabel")}</span></th>
    </tr></thead>
    <tbody>${rows.map((p) => tableRow(ctx, p, region))}</tbody>
  </table></div>`;
}

/** Hides trailing spec columns until the table fits, so the price and the add button stay in view. */
export function fitColumns(listEl: HTMLElement): void {
  const wrap = listEl.querySelector<HTMLElement>(".table-wrap");
  delete listEl.dataset.cols;
  if (!wrap) return;
  const total = wrap.querySelectorAll("thead .col-spec").length;
  for (let n = total - 1; n >= 0 && wrap.scrollWidth > wrap.clientWidth; n--) listEl.dataset.cols = String(n);
}

/** Draws the current page of the filtered list in the active view. */
export function renderList(ctx: CategoryCtx, listEl: HTMLElement, filtered: Product[], tableAllowed: boolean): void {
  const visible = filtered.slice(0, (ctx.page + 1) * PAGE_SIZE);
  listEl.classList.remove("list--table");
  if (visible.length === 0) {
    const { lang, targetSlotId: slot } = ctx;
    // Parts in the build that conflict with each other can rule out a whole category: say so.
    const buildHidesAll = ctx.compatOn && slot !== null && ctx.products.length > 0 &&
      !ctx.products.some((p) => isProductCompatibleWithBuild(p, slot, ctx.build.first, ctx.build.items));
    const clear = (label: string): Html => html`<button type="button" class="btn btn--primary" data-role="empty-clear">${label}</button>`;
    mount(
      listEl,
      buildHidesAll
        ? emptyBox({
            icon: "alert",
            tone: "warn",
            title: t(lang, "noneFitBuild"),
            body: t(lang, "noneFitBuildBody"),
            actions: html`${clear(t(lang, "showAllParts"))}
              <a class="btn btn--ghost" href="${buildPath(ctx.storedBuild)}">${t(lang, "builderNav")}</a>`,
          })
        : emptyBox({
            icon: "search",
            title: ctx.query.trim() ? html`${t(lang, "noMatchFor")} „<bdi>${ctx.query.trim()}</bdi>”` : t(lang, "noMatchFilters"),
            body: t(lang, "noMatchBody"),
            actions: html`${clear(t(lang, "clearSearchFilters"))}
              <a class="btn btn--ghost" href="${categoriesPath()}">${t(lang, "homeBrowseCta")}</a>`,
          })
    );
    return;
  }
  const asTable = ctx.view === "table" && tableAllowed;
  listEl.classList.toggle("list--table", asTable);
  mount(listEl, asTable ? tableMarkup(ctx, visible) : html`${visible.map((p) => cardRow(ctx, p))}`);
  fitColumns(listEl);
  bindThumbs(listEl);
  syncPickControls();
}

/** Footer under the list: "Showing 60 of 234" and the sentinel that loads the next batch. */
export function pagerMarkup(ctx: CategoryCtx, total: number): Html {
  const { lang } = ctx;
  if (total === 0) return html``;
  const locale = lang === "he" ? "he-IL" : "en-US";
  const shown = Math.min(total, (ctx.page + 1) * PAGE_SIZE);
  return html`<span class="pager__info">${showingText(lang, "1", shown.toLocaleString(locale), total.toLocaleString(locale))}</span>${shown < total ? html`<span class="pager__more" data-role="sentinel"><span class="state__spinner" aria-hidden="true"></span>${t(lang, "loading")}</span>` : ""}`;
}

/** Delegated interactions for the list host (set once; its content is replaced). */
export function bindList(ctx: CategoryCtx, listEl: HTMLElement, actions: CategoryActions): void {
  listEl.addEventListener("click", (e) => {
    const target = e.target as HTMLElement;

    const sortEl = target.closest<HTMLElement>("[data-sort]");
    if (sortEl) {
      ctx.params.sort = sortEl.dataset.sort as SortKey;
      ctx.sortTouched = true;
      ctx.container.querySelector<HTMLSelectElement>('[data-role="sort"]')!.value = ctx.params.sort;
      actions.update();
      return;
    }

    if (target.closest('[data-role="empty-clear"]')) {
      ctx.query = "";
      const search = ctx.container.querySelector<HTMLInputElement>('[data-role="search"]');
      if (search) search.value = "";
      // Relevance only made sense for the query that is now gone.
      if (!ctx.sortTouched) {
        ctx.params.sort = "price_asc";
        const sort = ctx.container.querySelector<HTMLSelectElement>('[data-role="sort"]');
        if (sort) sort.value = "price_asc";
      }
      clearAllFilters(ctx, actions);
      return;
    }

    const pickEl = target.closest<HTMLElement>("[data-pickadd]");
    if (pickEl) {
      const product = ctx.byId.get(pickEl.dataset.pickadd!);
      if (product) addPickedPart(ctx, product);
      return;
    }

    const quickEl = target.closest<HTMLButtonElement>("[data-quickadd]");
    if (quickEl) {
      if (quickEl.disabled) return;
      const product = ctx.byId.get(quickEl.dataset.quickadd!);
      const slot = product ? slotForCategory(product.category) : null;
      if (!product || !slot) return;
      const build = getStoredBuild();
      addToBuild(build, slot.id, product.id);
      setStoredBuild(build);
      const original = quickEl.innerHTML;
      quickEl.disabled = true;
      quickEl.classList.add("is-done");
      quickEl.innerHTML = html`${icon("check", 14)}<span>${t(ctx.lang, "addedLabel")}</span>`.value;
      const status = ctx.container.querySelector('[data-role="status"]');
      if (status) status.textContent = `${displayName(product)} — ${t(ctx.lang, "quickAddStatus")}`;
      window.setTimeout(() => {
        quickEl.disabled = false;
        quickEl.classList.remove("is-done");
        quickEl.innerHTML = original;
      }, 1300);
    }
  });

  // One open stores popover at a time.
  listEl.addEventListener(
    "toggle",
    (e) => {
      const opened = e.target as HTMLDetailsElement;
      if (!opened.open) return;
      listEl.querySelectorAll<HTMLDetailsElement>("details.stores[open]").forEach((d) => {
        if (d !== opened) d.open = false;
      });
    },
    true
  );
}
