import { BUILD_SLOTS, type BuildSlot } from "../../build";
import { formatPrice } from "../../format";
import { buildFootNote, pricedOf, t, vendorLabel } from "../../i18n";
import { icon } from "../../icons";
import { bestRegionOffer, effectivePrice, eilatMissingPriceLabel, eilatPrice, eilatStock, regionPrice, unpricedOffer } from "../../offers";
import { partNumberOf } from "../../partNames";
import { categoryHash, getRegion, MULTI_SLOTS, productHash } from "../../state";
import type { Product, Region } from "../../types";
import { dealChip } from "../../ui/deal";
import { emptyValue } from "../../ui/empty";
import { html, type Html } from "../../ui/html";
import { initialsOf, thumb } from "../../ui/thumb";
import { vendorTag } from "../../ui/vendor";
import { displayName, safeUrl } from "../../utils";
import { chipText, pickColumns } from "../category/columns";
import { buildPricing, type BuilderCtx } from "./parts";

const chooseHref = (slot: BuildSlot): string => categoryHash(slot.categories[0], { pick: slot.id });

/** Why a price is missing: spelled out in the active region, a dash with a tooltip in the other. */
function missingPrice(reason: string, active: boolean): Html {
  return active
    ? html`<span class="empty-val">${reason}</span>`
    : html`<span class="empty-val" title="${reason}"><span aria-hidden="true">—</span><span class="visually-hidden">${reason}</span></span>`;
}

/** One region's price cell; the active region's is the strong one and carries the deal chip. */
function priceTd(ctx: BuilderCtx, product: Product, region: Region): Html {
  const { lang, currency } = ctx;
  const active = region === getRegion();
  const price = region === "eilat" ? eilatPrice(product) : effectivePrice(product);
  const cls = `bt-price${region === "eilat" ? " bt-price--eilat" : ""}${active ? "" : " bt-price--alt"}`;
  const label = html`<span class="bt-price__label">${t(lang, region === "eilat" ? "eilatPriceHeading" : "priceHeading")}</span>`;
  const deal = active ? dealChip(bestRegionOffer(product, region), currency, lang, { alignEnd: true }) : html``;
  const value = price !== null
    ? html`<bdi>${formatPrice(price, currency, lang)}</bdi>${deal.value ? html`<span class="bt-price__deal">${deal}</span>` : ""}`
    : missingPrice(t(lang, region === "eilat" ? eilatMissingPriceLabel(product) : "notListed"), active);
  return html`<td class="${cls}">${label}${value}</td>`;
}

/** A column total, with how many parts it covers when some have no price there. */
function totalTd(ctx: BuilderCtx, region: Region, count: number): Html {
  const { lang, currency } = ctx;
  const pricing = buildPricing(ctx, region);
  const eilat = region === "eilat";
  const total = pricing.priced === 0 && count > 0 ? "—" : formatPrice(pricing.total, currency, lang);
  const label = pricing.incomplete ? (eilat ? "eilatSubtotal" : "subtotal") : eilat ? "eilatTotal" : "totalShort";
  return html`<td class="bt-total${eilat ? " bt-total--eilat" : ""}${region === getRegion() ? "" : " bt-total--alt"}">
    <span>${t(lang, label)}</span><b><bdi>${total}</bdi></b>${pricing.incomplete ? html`<small>${pricedOf(lang, pricing.priced, count)}</small>` : ""}
  </td>`;
}

/** "LGA1851 · Z890 · ATX": the key specs of a picked part, from the list columns. */
function partSpecs(product: Product, lang: BuilderCtx["lang"]): Html[] {
  return pickColumns([product], product.category)
    .map((field) => chipText(product, field, lang))
    .filter(Boolean)
    .slice(0, 4)
    .map((text, i) => html`${i > 0 ? " · " : ""}<bdi>${text}</bdi>`);
}

function partRow(ctx: BuilderCtx, slot: BuildSlot, product: Product, first: boolean, last: boolean): Html {
  const { lang } = ctx;
  const more = last && MULTI_SLOTS.has(slot.id)
    ? html`<a class="bt-more" href="${chooseHref(slot)}">${icon("plus", 13)}<span>${t(lang, "addAnother")}<span class="visually-hidden">: ${slot.label[lang]}</span></span></a>`
    : "";
  if (product.unavailable) {
    const partNo = partNumberOf(product.id);
    return html`<tr class="bt-row${first ? "" : " bt-row--extra"}">
      <th scope="row" class="bt-slot">${slot.label[lang]}</th>
      <td class="bt-part"><div class="bt-part__in"><span class="bt-part__text">${product.name
        ? html`<b dir="auto">${product.name}</b><span class="bt-part__sub">${t(lang, "partUnavailable")}</span>`
        : html`<b>${t(lang, "partUnavailable")}</b>${partNo ? html`<span class="bt-part__sub">${t(lang, "skuLabel")}: <bdi>${partNo}</bdi></span>` : ""}`}</span>
        <a class="btn btn--subtle btn--sm" href="${chooseHref(slot)}">${slot.choose[lang]}</a></div></td>
      <td class="bt-price">${emptyValue(lang)}</td><td class="bt-price bt-price--eilat"></td><td class="bt-store"></td><td class="bt-buy"></td>
      <td class="bt-x"><button type="button" class="x-btn" data-action="remove" data-slot="${slot.id}" data-id="${product.id}" aria-label="${t(lang, "removePart")}">${icon("trash", 16)}</button></td>
    </tr>`;
  }
  const region = getRegion();
  const offer = bestRegionOffer(product, region);
  const price = regionPrice(product, region);
  const inStock = region === "main" ? product.in_stock : eilatStock(product);
  const buy = offer ? safeUrl(offer.url) : null;
  const ask = unpricedOffer(product, region);
  const askUrl = ask ? safeUrl(ask.url) : null;
  const href = productHash(product.category, product.id) + "?pick=" + slot.id;
  const name = displayName(product);
  const specs = partSpecs(product, lang);
  return html`<tr class="bt-row${first ? "" : " bt-row--extra"}">
    <th scope="row" class="bt-slot">${first ? html`<a href="${chooseHref(slot)}">${slot.label[lang]}</a>` : html`<span class="visually-hidden">${slot.label[lang]}</span>`}</th>
    <td class="bt-part"><div class="bt-part__in">
      <a class="bt-part__thumb" href="${href}" tabindex="-1" aria-hidden="true">${thumb(product.thumb ?? product.image, initialsOf(product.brand, product.name), "sm")}</a>
      <span class="bt-part__text">
        <a class="bt-part__name" href="${href}" dir="auto">${name}</a>
        <span class="bt-part__sub">${specs.length > 0 ? specs : product.brand ?? ""}${inStock === true || price === null ? "" : html` <span class="row__out">· ${t(lang, inStock === null ? "eilatStockUnknown" : "outOfStock")}</span>`}</span>
        ${more}
      </span>
    </div></td>
    ${priceTd(ctx, product, "main")}
    ${priceTd(ctx, product, "eilat")}
    <td class="bt-store">${offer ? vendorTag(offer.vendor) : ask ? vendorTag(ask.vendor) : ""}</td>
    <td class="bt-buy">${buy && price !== null && offer
      ? html`<a class="btn btn--buy btn--sm" href="${buy}" target="_blank" rel="noopener noreferrer" aria-label="${t(lang, "toStore")}: ${vendorLabel(offer.vendor)}">${t(lang, "toStore")}</a>`
      : ask && askUrl
        ? html`<a class="btn btn--subtle btn--sm" href="${askUrl}" target="_blank" rel="noopener noreferrer" aria-label="${t(lang, "askShopCta")}: ${vendorLabel(ask.vendor)}">${t(lang, "toStore")}</a>`
        : ""}</td>
    <td class="bt-x"><button type="button" class="x-btn" data-action="remove" data-slot="${slot.id}" data-id="${product.id}" aria-label="${t(lang, "removePart")}: ${name}" title="${t(lang, "removePart")}">${icon("trash", 16)}</button></td>
  </tr>`;
}

function slotRows(ctx: BuilderCtx, slot: BuildSlot): Html {
  const { lang } = ctx;
  const list = ctx.parts.get(slot.id) ?? [];
  const label = slot.label[lang];
  if (list.length === 0) {
    return html`<tr class="bt-row bt-row--empty">
      <th scope="row" class="bt-slot"><a href="${chooseHref(slot)}">${label}</a></th>
      <td colspan="6" class="bt-choose"><a class="btn btn--subtle btn--sm" href="${chooseHref(slot)}">${icon("plus", 15)}<span>${slot.choose[lang]}</span></a></td>
    </tr>`;
  }
  return html`${list.map((p, i) => partRow(ctx, slot, p, i === 0, i === list.length - 1))}`;
}

/** The parts table: one row per picked part, a "choose" row per empty slot, the total in the foot. */
export function slotsMarkup(ctx: BuilderCtx): Html {
  const { lang } = ctx;
  const items = [...ctx.parts.values()].flat();
  const region = getRegion();
  const stores = new Set(items.map((p) => bestRegionOffer(p, region)?.vendor).filter(Boolean)).size;
  return html`<section class="card card--flush build-table-card" aria-label="${t(lang, "builderTitle")}">
    <div class="table-wrap"><table class="table build-table">
      <thead><tr>
        <th scope="col" class="bt-slot">${t(lang, "componentHeading")}</th>
        <th scope="col">${t(lang, "selectionHeading")}</th>
        <th scope="col" class="bt-price">${t(lang, "priceHeading")}</th>
        <th scope="col" class="bt-price bt-price--eilat" title="${t(lang, "eilatNote")}">${t(lang, "eilatPriceHeading")}</th>
        <th scope="col" class="bt-store">${t(lang, "storeHeading")}</th>
        <th scope="col"><span class="visually-hidden">${t(lang, "buyHeaderLabel")}</span></th>
        <th scope="col"><span class="visually-hidden">${t(lang, "removePart")}</span></th>
      </tr></thead>
      <tbody>${BUILD_SLOTS.map((slot) => slotRows(ctx, slot))}</tbody>
      <tfoot><tr>
        <td colspan="2" class="bt-note">${items.length > 0 ? buildFootNote(lang, items.length, stores) : t(lang, "buildEmptyNote")}</td>
        ${totalTd(ctx, "main", items.length)}
        ${totalTd(ctx, "eilat", items.length)}
        <td colspan="3" class="bt-foot-pad"></td>
      </tr></tfoot>
    </table></div>
    ${items.some((p) => eilatPrice(p) !== null) ? html`<p class="card__foot">${t(lang, "eilatNote")}</p>` : ""}
  </section>`;
}
