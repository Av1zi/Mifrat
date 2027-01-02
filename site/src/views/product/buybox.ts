import { formatPrice } from "../../format";
import { lastSeenText, t, vendorLabel, vendorsCount } from "../../i18n";
import { icon } from "../../icons";
import {
  bestRegionOffer,
  effectivePrice,
  eilatIsStale,
  eilatMissingPriceLabel,
  eilatPrice,
  eilatStock,
  isBundleOffer,
  isEilatOnly,
  regionOffers,
  regionPrice,
  sortOffers,
  unpricedOffer,
} from "../../offers";
import { getRegion } from "../../state";
import type { Currency, Lang, Offer, Product } from "../../types";
import { safeUrl } from "../../utils";
import { button } from "../../ui/button";
import { card } from "../../ui/card";
import { chip } from "../../ui/chip";
import { dealChip, wasPrice } from "../../ui/deal";
import { emptyValue } from "../../ui/empty";
import { html, type Html } from "../../ui/html";
import { compareButton, saveButton } from "../../ui/pick";
import { altPriceLine, eilatPriceCell, notInEilatLine, positivePrice, priceCell, stalePriceTag } from "../../ui/price";
import { initialsOf, thumb } from "../../ui/thumb";
import { vendorLogo } from "../../ui/vendor";

function stockLine(inStock: boolean | null, lang: Lang): Html {
  if (inStock === null) return html`<span class="stock">${t(lang, "eilatStockUnknown")}</span>`;
  return html`<span class="stock"><span class="status-dot ${inStock ? "status-dot--ok" : "status-dot--err"}" aria-hidden="true"></span>${inStock ? t(lang, "inStock") : t(lang, "outOfStock")}</span>`;
}

/**
 * Photo + price box: best price and where, the drop signal, the big buy
 * link, add-to-build, save/compare, and the variant pills.
 */
export function buyBoxMarkup(
  product: Product,
  lang: Lang,
  currency: Currency,
  canAdd: boolean,
  variants: Html,
  name: string
): Html {
  const region = getRegion();
  const offer = bestRegionOffer(product, region);
  const price = regionPrice(product, region);
  const url = offer ? safeUrl(offer.url) : null;
  // Every priced offer needs a whole-PC purchase: the part cannot be bought
  // alone, so the buy button is shown muted and says so.
  const bundle = isBundleOffer(offer);
  const ask = unpricedOffer(product, region);
  const askUrl = ask ? safeUrl(ask.url) : null;
  const inStock = region === "main" ? product.in_stock : eilatStock(product);
  const vendors = new Set(regionOffers(product, region).map((o) => o.vendor)).size;
  return html`<aside class="card card--flush buybox">
    <div class="buybox__photo">${thumb(product.image, initialsOf(product.brand, name), "xl", name, true)}</div>
    <div class="buybox__body">
      <div>
        <p class="buybox__label">${t(lang, "cheapest")}${region === "eilat" ? html` · ${t(lang, "regionEilat")}` : ""}</p>
        <div class="buybox__price">
          ${wasPrice(offer, currency, lang)}${ask ? html`<span class="empty-val">${t(lang, "askShopPrice")}</span>` : priceCell(price, currency, lang, "lg")}
          ${offer && price !== null ? html`<span class="buybox__where">${t(lang, "atVendor")} ${vendorLabel(offer.vendor)}${vendorLogo(offer.vendor)}</span>` : ""}
          ${stalePriceTag(offer?.stale, lang)}
          ${price !== null ? dealChip(offer, currency, lang) : ""}
          ${region === "eilat" && price === null
            ? notInEilatLine(effectivePrice(product), currency, lang, eilatMissingPriceLabel(product))
            : altPriceLine(effectivePrice(product), eilatPrice(product), isEilatOnly(product), region, currency, lang)}
        </div>
        <div class="buybox__signals" id="pdp-signals"></div>
        <p class="buybox__meta">${stockLine(inStock, lang)}<span aria-hidden="true">·</span><span>${vendorsCount(lang, vendors)}</span></p>
      </div>
      ${url && price !== null && offer
        ? html`<a class="buy-cta${bundle ? " buy-cta--bundle" : ""}" href="${url}" target="_blank" rel="noopener noreferrer">
            ${icon(bundle ? "tower" : "cart", 20)}
            <span class="buy-cta__text"><span>${t(lang, bundle ? "bundleOnlyCta" : "buyLabel")}</span><small>${t(lang, "atVendor")} ${vendorLabel(offer.vendor)}</small></span>
            <span class="buy-cta__price">${formatPrice(price, currency, lang)}</span>
          </a>`
        : ask && askUrl
          ? html`<a class="buy-cta buy-cta--bundle" href="${askUrl}" target="_blank" rel="noopener noreferrer">
            ${icon("external", 20)}
            <span class="buy-cta__text"><span>${t(lang, "askShopCta")}</span><small>${t(lang, "atVendor")} ${vendorLabel(ask.vendor)}${ask.bundle_only ? html` · ${t(lang, "bundleOnlyCta")}` : ""}</small></span>
          </a>`
          : ""}
      ${canAdd ? button({ label: t(lang, "addToPartList"), icon: icon("plus", 16), variant: "primary", id: "pdp-add", className: "btn--block" }) : ""}
      <div class="buybox__tools">${saveButton(product, lang, true)}${compareButton(product, lang)}</div>
      ${variants}
    </div>
  </aside>`;
}

/**
 * Phone-only bar pinned to the bottom of the product page once the buy box
 * has scrolled away: best price, where, and the same store link.
 */
export function buyBarMarkup(product: Product, lang: Lang, currency: Currency): Html {
  const region = getRegion();
  const offer = bestRegionOffer(product, region);
  const price = regionPrice(product, region);
  const url = offer ? safeUrl(offer.url) : null;
  if (!offer || !url || price === null) return html``;
  const bundle = isBundleOffer(offer);
  return html`<div class="buybar is-concealed" data-role="buybar" aria-hidden="true">
    <div class="buybar__price">
      ${priceCell(price, currency, lang, "md")}
      <span class="buybar__where">${t(lang, "atVendor")} ${vendorLabel(offer.vendor)}</span>
      ${stalePriceTag(offer.stale, lang)}
      ${altPriceLine(effectivePrice(product), eilatPrice(product), isEilatOnly(product), region, currency, lang)}
    </div>
    ${button({
      label: t(lang, bundle ? "bundleOnlyCta" : "toStore"),
      icon: icon(bundle ? "tower" : "external", 16),
      variant: bundle ? "outline" : "buy",
      href: url,
      external: true,
      className: "buybar__cta",
      ariaLabel: `${t(lang, "toStore")}: ${vendorLabel(offer.vendor)}`,
    })}
  </div>`;
}

const offerKey = (o: Offer): string => `${o.vendor}|${o.eilat_url ?? o.url}`;

/** Offers table, cheapest in-stock first, the best price highlighted. */
export function offersCard(product: Product, lang: Lang, currency: Currency, noStore: string[] = []): Html {
  const region = getRegion();
  const offers = sortOffers(regionOffers(product, region));
  const best = bestRegionOffer(product, region);
  const showEilatColumn = region === "main";
  const originalOf = region === "eilat"
    ? new Map([...product.offers, ...(product.eilat_alternates ?? [])].map((o) => [offerKey(o), o]))
    : null;
  const eilatHeading = t(lang, "eilatPriceHeading");
  // Shipping is rarely published (currently none of the ~6k listings): show
  // the column only when an offer supplies it, and the total only when
  // shipping can change it.
  const showShipping = offers.some((o) => o.shipping !== null && o.shipping !== undefined);
  const showTotal = offers.some((o) => (o.shipping ?? 0) > 0);
  const columnCount = 5 + Number(showEilatColumn) + Number(showShipping) + Number(showTotal);
  const latest = offers.map((o) => o.last_seen).sort().at(-1);

  const rows = offers.map((offer) => {
    const price = positivePrice(offer.price);
    const total = (price ?? 0) + (offer.shipping ?? 0);
    const url = safeUrl(offer.url);
    const isBest = offer === best;
    const seen = lastSeenText(lang, offer.last_seen);
    const original = originalOf?.get(offerKey(offer));
    return html`<tr class="${isBest ? "is-best" : offer.in_stock ? "" : "is-out"}">
      <th scope="row"><span class="offer-store">${vendorLogo(offer.vendor)}<b>${vendorLabel(offer.vendor)}</b></span></th>
      <td><span class="offer-price">${wasPrice(offer, currency, lang)}${priceCell(price, currency, lang)}${isBest && offers.length > 1 ? chip(t(lang, "cheapest"), { tone: "ok" }) : ""}${price !== null ? dealChip(offer, currency, lang) : ""}${original ? altPriceLine(original.price, original.eilat_price, original.eilat_only === true, region, currency, lang) : ""}</span></td>
      ${showEilatColumn ? html`<td class="col-eilat-price">
        <span class="offer-mobile-label" aria-hidden="true">${eilatHeading}</span>
        ${eilatPriceCell(offer.eilat_price, currency, lang, { only: offer.eilat_only, stale: eilatIsStale(offer) })}
      </td>` : ""}
      ${showShipping
        ? html`<td>${offer.shipping === null || offer.shipping === undefined
            ? emptyValue(lang)
            : offer.shipping === 0
              ? chip(t(lang, "freeShipping"), { tone: "ok" })
              : formatPrice(offer.shipping, currency, lang)}</td>`
        : ""}
      <td>${showEilatColumn ? html`<span class="offer-mobile-label" aria-hidden="true">${t(lang, "regularStockHeading")}: </span>` : ""}${stockLine(showEilatColumn ? offer.in_stock : (offer.eilat_in_stock ?? null), lang)}</td>
      ${showTotal ? html`<td>${price !== null ? formatPrice(total, currency, lang) : emptyValue(lang)}</td>` : ""}
      <td class="offer-seen">${seen}${offer.stale ? html`<span class="offer-stale" title="${t(lang, "staleData")}">${icon("clock", 14)}<span class="visually-hidden">${t(lang, "staleData")}</span></span>` : ""}</td>
      <td class="col-action">${url && (price !== null || !showEilatColumn || !(offer.eilat_only || positivePrice(offer.eilat_price) !== null))
        ? button({ label: t(lang, "toStore"), icon: icon("external", 14), variant: price === null || isBundleOffer(offer) ? "outline" : "buy", size: "sm", href: url, external: true, ariaLabel: `${t(lang, "toStore")}: ${vendorLabel(offer.vendor)}` })
        : emptyValue(lang)}</td>
    </tr>`;
  });

  return card(
    html`<div class="table-wrap offers-wrap"><table class="table offers-table${showEilatColumn ? " offers-table--two-prices" : ""}">
        <thead><tr>
          <th scope="col">${t(lang, "merchantHeading")}</th>
          <th scope="col">${showEilatColumn ? t(lang, "regularPriceHeading") : eilatHeading}</th>
          ${showEilatColumn ? html`<th scope="col" class="col-eilat-price">${eilatHeading}</th>` : ""}
          ${showShipping ? html`<th scope="col">${t(lang, "shippingHeading")}</th>` : ""}
          <th scope="col">${t(lang, showEilatColumn ? "regularStockHeading" : "availability")}</th>
          ${showTotal ? html`<th scope="col">${t(lang, "totalHeading")}</th>` : ""}
          <th scope="col">${t(lang, "lastUpdated")}</th>
          <th scope="col"><span class="visually-hidden">${t(lang, "buyHeaderLabel")}</span></th>
        </tr></thead>
        <tbody>${rows.length > 0 ? rows : html`<tr><td colspan="${columnCount}">${emptyValue(lang)}${region === "eilat" ? html` ${t(lang, eilatMissingPriceLabel(product))}` : ""}</td></tr>`}</tbody>
      </table></div>
      ${region === "eilat" || offers.some((o) => positivePrice(o.eilat_price) !== null)
        ? html`<p class="card__foot">${t(lang, "eilatNote")}${region === "eilat" && noStore.length > 0 ? html` ${t(lang, "eilatNoStore")}: ${noStore.map((v) => vendorLabel(v)).join(", ")}.` : ""}</p>`
        : ""}
      <p class="card__foot">${t(lang, "disclaimer")}</p>`,
    {
      title: region === "eilat" ? `${t(lang, "pricesHeading")} · ${t(lang, "regionEilat")}` : t(lang, "pricesHeading"),
      sub: html`${vendorsCount(lang, new Set(offers.map((o) => o.vendor)).size)}${latest ? html` · ${lastSeenText(lang, latest)}` : ""}`,
      flush: true,
      id: "pdp-offers",
    }
  );
}
