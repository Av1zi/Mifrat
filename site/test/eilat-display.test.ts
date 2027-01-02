import { beforeEach, describe, expect, it, vi } from "vitest";
import { t } from "../src/i18n";
import type { Offer, Region } from "../src/types";
import { product } from "./fixtures";
import { html } from "../src/ui/html";
import { buyBarMarkup, buyBoxMarkup, offersCard } from "../src/views/product/buybox";
import { similarMarkup } from "../src/views/product/similar";
import { bestRegionOffer, eilatMissingPriceLabel, eilatStock } from "../src/offers";
import { buildPricing, type BuilderCtx } from "../src/views/builder/parts";

const region = vi.hoisted(() => ({ value: "main" as Region }));
vi.mock("../src/state", async (original) => ({
  ...(await original<object>()),
  getRegion: () => region.value,
}));

const offer: Offer = {
  vendor: "tms",
  url: "https://tms.co.il/example",
  price: 1180,
  eilat_price: 1000,
  eilat_in_stock: true,
  in_stock: true,
  stale: false,
  last_seen: "2026-11-20",
};
const p = product(
  "cpu:test",
  "Test CPU",
  {},
  {
    category: "cpu",
    min_price: 1180,
    eilat_min_price: 1000,
    offers: [offer],
  }
);

describe("Eilat price display", () => {
  beforeEach(() => {
    region.value = "main";
  });

  it("keeps the main price and adds Eilat in the mobile buy bar", () => {
    const markup = buyBarMarkup(p, "en", "ILS").value;
    expect(markup).toContain("1,180");
    expect(markup).toContain("price-alt--eilat");
    expect(markup).toContain("1,000");
  });

  it("highlights the Eilat line in the buy box", () => {
    const markup = buyBoxMarkup(p, "he", "ILS", false, html``, p.name).value;
    expect(markup).toMatch(/class="price-alt__badge" title="[^"]+">באילת/);
  });

  it("names the shop next to each price in the copied parts list", async () => {
    const { exportLines } = await import("../src/views/builder/parts");
    vi.stubGlobal("location", { origin: "https://mifrat.me", pathname: "/" });
    const ctx = {
      lang: "he",
      currency: "ILS",
      parts: new Map([["cpu", [p]]]),
    } as unknown as BuilderCtx;
    expect(exportLines(ctx, "text").split("\n")[0]).toMatch(/ @ TMS$/);
    vi.unstubAllGlobals();
  });

  it("gives each vendor its own Eilat cell, including missing and Eilat-only prices", () => {
    const mixed = {
      ...p,
      offers: [
        { ...offer, eilat_stale: true },
        {
          ...offer,
          vendor: "ivory",
          price: 1260,
          eilat_price: undefined,
          stale: true,
        },
        {
          ...offer,
          vendor: "ksp",
          price: null,
          in_stock: false,
          eilat_price: 900,
          eilat_only: true,
        },
      ],
    };
    const markup = offersCard(mixed, "en", "ILS").value;
    const cells = Array.from(
      markup.matchAll(/<td class="col-eilat-price">([\s\S]*?)<\/td>/g),
      ([, cell]) => cell
    );
    expect(markup).toContain('<th scope="col" class="col-eilat-price">Eilat price</th>');
    expect(markup).not.toContain("price-alt--eilat");
    expect(cells).toHaveLength(3);
    expect(cells[0]).toContain("1,000");
    expect(cells[0]).toContain(t("en", "staleData"));
    expect(cells[1]).toContain(t("en", "notListed"));
    expect(cells[1]).not.toContain(t("en", "staleData"));
    expect(cells[2]).toContain("900");
    expect(cells[2]).toContain(t("en", "eilatOnlyLine"));
  });

  it("links to the shop when it publishes no price", () => {
    const { eilat_price: _price, ...plain } = offer;
    const asks = product(
      "cpu:ask",
      "Xeon",
      {},
      { category: "cpu", min_price: null, offers: [{ ...plain, price: null, bundle_only: true }] }
    );
    for (const lang of ["en", "he"] as const) {
      const box = buyBoxMarkup(asks, lang, "ILS", true, html``, asks.name).value;
      expect(box).toContain(t(lang, "askShopPrice"));
      expect(box).toContain(t(lang, "askShopCta"));
      expect(box).toContain(t(lang, "bundleOnlyCta"));
      expect(box).toContain(`href="${offer.url}"`);
      expect(offersCard(asks, lang, "ILS").value).toContain(`href="${offer.url}"`);
    }
    // A part with a price keeps its buy button.
    const priced = buyBoxMarkup(p, "en", "ILS", true, html``, p.name).value;
    expect(priced).not.toContain(t("en", "askShopPrice"));
  });

  it("shows the regular secondary price after switching to Eilat", () => {
    region.value = "eilat";
    const markup = buyBarMarkup(p, "en", "ILS").value;
    expect(markup).toContain("Regular");
    expect(markup).toContain("1,180");
    const table = offersCard(p, "en", "ILS").value;
    expect(table).not.toContain("col-eilat-price");
    expect(table).toContain('<th scope="col">Eilat price</th>');
    expect(table).toMatch(/class="price-alt">Regular .*1,180/);
  });

  it("labels the displayed offer when its price is stale, using the active region", () => {
    const stale = {
      ...offer,
      vendor: "ksp",
      url: "https://ksp.co.il/web/item/1",
      price: 1100,
      eilat_price: 900,
      stale: true,
      eilat_stale: false,
    };
    const mixed = { ...p, offers: [offer, stale] };
    const box = () => buyBoxMarkup(mixed, "he", "ILS", false, html``, p.name).value;
    const bar = () => buyBarMarkup(mixed, "en", "ILS").value;
    expect(box()).toContain(t("he", "staleData"));
    expect(bar()).toContain(t("en", "staleData"));

    region.value = "eilat";
    expect(box()).not.toContain(t("he", "staleData"));
    expect(bar()).not.toContain(t("en", "staleData"));
  });

  it("does not invent an Eilat price when none was scraped", () => {
    const absent = product(
      "cpu:none",
      "No Eilat",
      {},
      {
        offers: [{ ...offer, eilat_price: undefined }],
      }
    );
    expect(buyBarMarkup(absent, "en", "ILS").value).not.toContain("price-alt--eilat");
  });

  it("keeps a listed but unpriced Eilat offer and its own stock", () => {
    region.value = "eilat";
    const listed = {
      ...p,
      eilat_min_price: undefined,
      offers: [{ ...offer, eilat_price: undefined, eilat_presence: true }],
    };
    expect(eilatMissingPriceLabel(listed)).toBe("eilatPriceUnknown");
    expect(eilatStock(listed)).toBe(true);
    expect(buyBoxMarkup(listed, "en", "ILS", false, html``, listed.name).value).toContain(
      "Eilat price unavailable"
    );
    expect(offersCard(listed, "en", "ILS").value).toContain("In stock");
    const unknown = { ...listed, offers: [{ ...listed.offers[0], eilat_in_stock: undefined }] };
    expect(offersCard(unknown, "en", "ILS").value).toContain("Eilat stock unknown");
  });

  it("uses the regional listing link and ages saved negative observations", () => {
    const alternate = { ...offer, eilat_price: 900, eilat_url: "https://tms.co.il/alternate" };
    expect(bestRegionOffer({ ...p, eilat_alternates: [alternate] }, "eilat")?.url).toBe(
      alternate.eilat_url
    );
    const absent = {
      ...p,
      offers: [
        { ...offer, eilat_presence: false, eilat_fresh_until: Date.UTC(2020, 0, 1, 21) / 1000 },
      ],
    };
    expect(eilatMissingPriceLabel(absent)).toBe("eilatAvailabilityUnknown");
  });

  it("marks a build with missing regional prices as incomplete", () => {
    region.value = "eilat";
    const unpriced = { ...p, eilat_min_price: undefined, offers: [] };
    const ctx = {
      parts: new Map([
        ["cpu", [p]],
        ["gpu", [unpriced]],
      ]),
    } as BuilderCtx;
    expect(buildPricing(ctx)).toEqual({ total: 1000, incomplete: true, priced: 1 });
  });

  it("marks a main-region build with an Eilat-only part as incomplete (subtotal, not total)", () => {
    region.value = "main";
    const eilatOnly = { ...p, id: "gpu:eilat-only", min_price: null, offers: [] };
    const ctx = {
      parts: new Map([
        ["cpu", [p]],
        ["gpu", [eilatOnly]],
      ]),
    } as BuilderCtx;
    expect(buildPricing(ctx)).toEqual({ total: 1180, incomplete: true, priced: 1 });
  });

  it("sorts unknown prices last in both directions", async () => {
    region.value = "main";
    const { currentList } = await import("../src/views/category/data");
    const priced = (id: string, price: number | null) =>
      product(id, id, {}, { category: "cpu", min_price: price, offers: [] });
    const products = [
      priced("p300", 300),
      priced("p100", 100),
      priced("pUnknown", null),
      priced("p200", 200),
    ];
    const ctx = (sort: string) =>
      ({
        products,
        query: "",
        params: {
          q: "",
          sort,
          stockOnly: false,
          filters: {},
          ranges: {},
          productId: null,
          pick: null,
        },
      }) as unknown as Parameters<typeof currentList>[0];
    expect(currentList(ctx("price_desc")).map((x) => x.id)).toEqual([
      "p300",
      "p200",
      "p100",
      "pUnknown",
    ]);
    expect(currentList(ctx("price_asc")).map((x) => x.id)).toEqual([
      "p100",
      "p200",
      "p300",
      "pUnknown",
    ]);
  });

  it("includes Eilat prices on similar product cards", () => {
    const base = product(
      "cpu:base",
      "Base CPU",
      { socket: "AM5" },
      { brand: "AMD", category: "cpu", min_price: 1180, eilat_min_price: 1000 }
    );
    const other = product(
      "cpu:other",
      "Other CPU",
      { socket: "AM5" },
      {
        brand: "AMD",
        category: "cpu",
        offers: [offer],
        min_price: 1180,
        eilat_min_price: 1000,
      }
    );
    expect(similarMarkup(base, [base, other], "en", "ILS", () => false)?.value).toContain(
      "price-alt--eilat"
    );
  });
});
