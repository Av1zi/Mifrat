import { describe, expect, it } from "vitest";
import indexHtml from "../index.html?raw";
import { parseRoute, productPath } from "../src/state";
import { appShell, movedPages, pageFile, sitemap, staticPages } from "../src/staticPages";
import type { Offer, Product, SiteMeta } from "../src/types";

const offer = (extra: Partial<Offer>): Offer => ({
  vendor: "tms",
  url: "https://tms.co.il/x",
  price: 1500,
  in_stock: true,
  last_seen: "2027-01-01",
  stale: false,
  ...extra,
});
const cpu = (id: string, extra: Partial<Product> = {}): Product =>
  ({
    id,
    name: 'AMD "Ryzen" </script> 7',
    category: "cpu",
    brand: "AMD",
    model: "9800X3D",
    image: "/images/tms/a.webp",
    vendor_count: 2,
    min_price: 1500,
    in_stock: true,
    offers: [
      offer({}),
      offer({ vendor: "1pc", price: 1600 }),
      offer({ vendor: "ivory", price: 1400, in_stock: false }),
      offer({ vendor: "ivory", price: 900, condition: "used" } as Partial<Offer>),
    ],
    specs: { socket: "AM5" },
    ...extra,
  }) as Product;

const meta = {
  categories: [
    { id: "cpu", count: 2 },
    { id: "other", count: 1 },
  ],
} as unknown as SiteMeta;
const unpriced = cpu("mpn:cpu:b", { offers: [offer({ price: null })], min_price: null });
const products = new Map([
  ["cpu", [cpu("mpn:cpu:a"), unpriced]],
  ["other", [cpu("mpn:other:z")]],
]);
const pages = staticPages(meta, products, 3);
const file = (path: string) =>
  pageFile(
    indexHtml,
    pages.find((p) => p.path === path)!
  );
const jsonLd = (html: string) =>
  [...html.matchAll(/<script type="application\/ld\+json">(.*?)<\/script>/g)].map((m) =>
    JSON.parse(m[1]!)
  );

describe("static pages", () => {
  it("gives a product its own title, address, content and price data", () => {
    const html = file("/p/cpu/mpn~cpu~a");
    expect(html).toContain('<link rel="canonical" href="https://mifrat.me/p/cpu/mpn~cpu~a" />');
    expect(html).toMatch(/<title>AMD &quot;Ryzen&quot; .*\| מפרט<\/title>/);
    expect(html).toContain('content="https://mifrat.me/images/tms/a.webp"');
    expect(html).not.toContain("og:image:width");
    expect(html).toContain("AM5");
    const product = jsonLd(html).find((d) => d["@type"] === "Product");
    // The sold-out and the used offer are not prices a buyer can count on.
    expect(product.offers).toEqual({
      "@type": "AggregateOffer",
      priceCurrency: "ILS",
      lowPrice: 1500,
      highPrice: 1600,
      offerCount: 2,
      availability: "https://schema.org/InStock",
    });
    expect(product.name).toBe('AMD "Ryzen" </script> 7');
  });

  it("claims no price for a product without one", () => {
    expect(jsonLd(file("/p/cpu/mpn~cpu~b")).map((d) => d["@type"])).toEqual(["BreadcrumbList"]);
  });

  it("links every product from its category and leaves the hidden category out", () => {
    const html = file("/c/cpu");
    expect(html).toContain('href="/p/cpu/mpn~cpu~a"');
    expect(html).toContain('href="/p/cpu/mpn~cpu~b"');
    expect(pages.some((p) => p.path.includes("other"))).toBe(false);
  });

  it("writes only addresses the app opens", () => {
    for (const page of pages) {
      Object.defineProperty(globalThis, "location", {
        value: new URL(page.path, "https://mifrat.me"),
        configurable: true,
      });
      expect(parseRoute().view, page.path).not.toBe("notfound");
    }
    Reflect.deleteProperty(globalThis, "location");
  });

  it("keeps personal pages and the bare app out of search results", () => {
    for (const html of [file("/saved"), file("/compare"), file("/search"), appShell(indexHtml)]) {
      expect(html).toContain('<meta name="robots" content="noindex" />');
      expect(html).not.toContain('rel="canonical"');
    }
    const xml = sitemap(pages);
    expect(xml).toContain("<loc>https://mifrat.me/p/cpu/mpn~cpu~a</loc>");
    expect(xml).not.toMatch(/#|saved|compare|search/);
  });

  it("knows where a retired product went", () => {
    const aliases = { "mpn:cpu:old": "mpn:cpu:a", "mpn:cpu:gone": "mpn:cpu:nowhere" };
    expect(movedPages(aliases, products)).toEqual({
      "mpn:cpu:old": productPath("cpu", "mpn:cpu:a"),
    });
  });
});
