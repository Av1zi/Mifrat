import { describe, expect, it } from "vitest";
import { bestOffer, effectivePrice, sortOffers } from "../src/offers";
import type { Offer } from "../src/types";
import { product } from "./fixtures";

function offer(vendor: string, price: number, extra: Partial<Offer> = {}): Offer {
  return {
    vendor,
    url: `https://${vendor}.example/p`,
    price,
    in_stock: true,
    last_seen: "2026-11-10",
    stale: false,
    ...extra,
  };
}

describe("bundle-only offers (owner Q1)", () => {
  const plain = offer("ksp", 500);
  const bundle = offer("tms", 400, { bundle_only: true });

  it("never outrank a priced plain offer", () => {
    const p = product("gpu:1", "Card", {}, { offers: [bundle, plain] });
    expect(bestOffer(p)).toBe(plain);
    expect(effectivePrice(p)).toBe(500);
  });

  it("outrank even an in-stock bundle when the plain offer is out of stock", () => {
    const out = offer("ksp", 500, { in_stock: false });
    expect(bestOffer(product("gpu:2", "Card", {}, { offers: [bundle, out] }))).toBe(out);
  });

  it("win when they are all a product has", () => {
    expect(bestOffer(product("gpu:3", "Card", {}, { offers: [bundle] }))).toBe(bundle);
  });

  it("a new-PC deal stays a plain offer at its regular price", () => {
    const deal = offer("tms", 450, { new_pc_deal: true, promo_price: 380 });
    expect(bestOffer(product("gpu:4", "Card", {}, { offers: [plain, deal] }))).toBe(deal);
  });

  it("sort after plain offers of the same stock state", () => {
    expect(sortOffers([bundle, plain])).toEqual([plain, bundle]);
  });
});

describe("equal prices (mirrors matching.choose_best_offer)", () => {
  const stale = offer("ivory", 899, { stale: true, last_seen: "2026-11-12" });
  const fresh = offer("ksp", 899, { last_seen: "2026-11-13" });

  it("credit today's price over a stale one", () => {
    expect(bestOffer(product("cpu:1", "CPU", {}, { offers: [stale, fresh] }))).toBe(fresh);
  });

  it("list today's price first", () => {
    expect(sortOffers([stale, fresh])).toEqual([fresh, stale]);
  });

  it("still let a cheaper stale price win", () => {
    const cheaper = offer("ivory", 850, { stale: true });
    expect(bestOffer(product("cpu:2", "CPU", {}, { offers: [fresh, cheaper] }))).toBe(cheaper);
  });
});

describe("used and refurbished offers", () => {
  const fresh = offer("tms", 246);

  it("never set the price of a part someone sells new", () => {
    for (const condition of ["used", "refurbished"] as const) {
      const old = offer("ivory", 199, { condition });
      const p = product("cooler:1", "Cooler", {}, { offers: [old, fresh] });
      expect(bestOffer(p)).toBe(fresh);
      expect(sortOffers([old, fresh])).toEqual([fresh, old]);
    }
  });

  it("win when nobody sells the part new", () => {
    const old = offer("1pc", 107, { condition: "used" });
    expect(effectivePrice(product("cpu:1", "CPU", {}, { offers: [old] }))).toBe(107);
  });
});
