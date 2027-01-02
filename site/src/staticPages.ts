/**
 * The HTML file each public address is served with (scripts/build-pages.mjs
 * writes them after the Vite build). Search engines and chat apps read the
 * title, description, price and links from it without running the app; for
 * visitors the app replaces the content as soon as it starts.
 *
 * Everything here runs in Node at build time, never in the browser.
 */
import {
  attributeLabel,
  categoryLabel,
  categoryMetaDesc,
  categoryTitle,
  HIDDEN_CATEGORY,
  homeHeroSub,
  productMetaDesc,
  productTitle,
  t,
  vendorLabel,
} from "./i18n";
import { formatPrice } from "./format";
import { bestOffer, effectivePrice, sortOffers } from "./offers";
import { displaySpecFields, formatSpecValue, specValue } from "./specs";
import {
  accessibilityPath,
  buildPath,
  categoriesPath,
  categoryPath,
  cookiesPath,
  dropsPath,
  homePath,
  privacyPath,
  productPath,
  termsPath,
} from "./state";
import { pageTitle } from "./titles";
import type { Product, SiteMeta } from "./types";
import { html, type Html } from "./ui/html";
import { pageHero, type Crumb } from "./ui/pageHero";
import { positivePrice } from "./ui/price";
import { displayName, esc, safeImageUrl, skuOf } from "./utils";

/** Keep in step with index.html, public/robots.txt and the Worker (test/origin.test.ts). */
export const SITE_ORIGIN = "https://mifrat.me";

/** Visitors who never chose a language get Hebrew, and so do search engines. */
const LANG = "he";

export interface StaticPage {
  /** Address on the site; the file is the same path plus ".html". */
  path: string;
  /** Full text of <title>. */
  title: string;
  description: string;
  body: Html;
  /** Site path of the picture for link previews; the site's own when missing. */
  image?: string | null;
  /** schema.org objects that let Google show a price and the page's place in the site. */
  data?: object[];
  /** Kept out of search results and the sitemap: pages about one visitor. */
  hidden?: boolean;
}

type Shop = Pick<SiteMeta, "categories">;

const breadcrumbs = (origin: string, crumbs: Array<[name: string, path: string]>): object => ({
  "@context": "https://schema.org",
  "@type": "BreadcrumbList",
  itemListElement: crumbs.map(([name, path], i) => ({
    "@type": "ListItem",
    position: i + 1,
    name,
    item: origin + path,
  })),
});

/** Only prices anyone can pay today count: no whole-PC-only or used offers while a plain one exists. */
function offerData(product: Product): object | null {
  const best = bestOffer(product);
  if (!best) return null;
  const same = product.offers.filter(
    (o) =>
      positivePrice(o.price) !== null &&
      o.in_stock === best.in_stock &&
      Boolean(o.bundle_only) === Boolean(best.bundle_only) &&
      Boolean(o.condition) === Boolean(best.condition)
  );
  const prices = same.map((o) => o.price as number);
  return {
    "@type": "AggregateOffer",
    priceCurrency: "ILS",
    lowPrice: Math.min(...prices),
    highPrice: Math.max(...prices),
    offerCount: same.length,
    availability: `https://schema.org/${best.in_stock ? "InStock" : "OutOfStock"}`,
  };
}

function productPage(product: Product, origin: string): StaticPage {
  const { category } = product;
  const name = displayName(product);
  const label = categoryLabel(category, LANG);
  const path = productPath(category, product.id);
  const price = effectivePrice(product);
  const priceText = price === null ? null : formatPrice(price, "ILS", LANG);
  const description = productMetaDesc(LANG, name, product.vendor_count, priceText);
  const image = safeImageUrl(product.image);
  const brand = product.brand?.trim();
  const offers = offerData(product);
  const specs = displaySpecFields(category)
    .map((f) => [attributeLabel(f.name, LANG, category), formatSpecValue(specValue(product, f.name), LANG)])
    .filter(([, value]) => value !== "");
  return {
    path,
    title: pageTitle(LANG, productTitle(LANG, name)),
    description,
    image,
    data: [
      breadcrumbs(origin, [
        [t(LANG, "homeCrumb"), homePath()],
        [label, categoryPath(category)],
        [name, path],
      ]),
      // Google reports a product without a price as an error, so it gets none.
      ...(offers
        ? [
            {
              "@context": "https://schema.org",
              "@type": "Product",
              name,
              url: origin + path,
              description,
              sku: skuOf(product),
              ...(image ? { image: origin + image } : {}),
              ...(brand ? { brand: { "@type": "Brand", name: brand } } : {}),
              offers,
            },
          ]
        : []),
    ],
    body: html`${hero(name, description, [
        { label: t(LANG, "allCategoriesTitle"), href: categoriesPath() },
        { label, href: categoryPath(category) },
      ], true)}
      ${image ? html`<img src="${image}" alt="${name}" width="256">` : ""}
      <ul>${sortOffers(product.offers ?? []).map((o) => {
        const amount = positivePrice(o.price);
        return html`<li>${vendorLabel(o.vendor)}: ${amount === null ? t(LANG, "notListed") : formatPrice(amount, "ILS", LANG)} (${t(LANG, o.in_stock ? "inStock" : "outOfStock")})</li>`;
      })}</ul>
      <h2>${t(LANG, "specsHeading")}</h2>
      <dl>${specs.map(([key, value]) => html`<dt>${key}</dt><dd><bdi>${value}</bdi></dd>`)}</dl>`,
  };
}

function hero(title: string, sub: string, crumbs: Crumb[] = [], latin = false): Html {
  return pageHero({ lang: LANG, title, sub, crumbs, titleDir: latin ? "auto" : undefined });
}

/** A page whose whole content the app draws: a heading and one line about it. */
function plainPage(path: string, heading: string, description: string, hidden = false): StaticPage {
  return { path, title: pageTitle(LANG, heading), description, body: hero(heading, description), hidden };
}

/** Every page with an address of its own. `products` maps a category id to its rows. */
export function staticPages(meta: Shop, products: Map<string, Product[]>, stores: number, origin = SITE_ORIGIN): StaticPage[] {
  const categories = meta.categories.filter((c) => c.count > 0 && c.id !== HIDDEN_CATEGORY && products.has(c.id));
  const categoryList = html`<ul>${categories.map((c) => html`<li><a href="${categoryPath(c.id)}">${categoryLabel(c.id, LANG)}</a></li>`)}</ul>`;
  const about = t(LANG, "metaDescription");
  const pages: StaticPage[] = [
    {
      path: homePath(),
      title: pageTitle(LANG, t(LANG, "homePageTitle")),
      description: about,
      data: [
        {
          "@context": "https://schema.org",
          "@type": "WebSite",
          name: "Mifrat",
          alternateName: ["מפרט", "mifrat.me"],
          url: `${origin}/`,
        },
      ],
      body: html`${hero(t(LANG, "homePageTitle"), homeHeroSub(LANG, stores))}${categoryList}`,
    },
    { ...plainPage(categoriesPath(), t(LANG, "allCategoriesTitle"), t(LANG, "metaCategoriesDesc")), body: html`${hero(t(LANG, "allCategoriesTitle"), t(LANG, "metaCategoriesDesc"))}${categoryList}` },
    plainPage(buildPath({}), t(LANG, "builderPageTitle"), t(LANG, "metaBuilderDesc")),
    plainPage(dropsPath(), t(LANG, "dropsNav"), t(LANG, "dropsPageSub")),
    plainPage(privacyPath(), t(LANG, "privacyTitle"), about),
    plainPage(termsPath(), t(LANG, "termsTitle"), about),
    plainPage(cookiesPath(), t(LANG, "cookiesTitle"), about),
    plainPage(accessibilityPath(), t(LANG, "accessibilityTitle"), about),
    plainPage("/compare", t(LANG, "compareTitle"), t(LANG, "metaCompareDesc"), true),
    plainPage("/saved", t(LANG, "savedNav"), t(LANG, "metaSavedDesc"), true),
    plainPage("/search", t(LANG, "searchTitle"), about, true),
  ];
  for (const { id } of categories) {
    const label = categoryLabel(id, LANG);
    const rows = products.get(id)!;
    const description = categoryMetaDesc(LANG, label, rows.length);
    pages.push({
      path: categoryPath(id),
      title: pageTitle(LANG, categoryTitle(LANG, label)),
      description,
      data: [breadcrumbs(origin, [[t(LANG, "homeCrumb"), homePath()], [label, categoryPath(id)]])],
      body: html`${hero(label, description, [{ label: t(LANG, "allCategoriesTitle"), href: categoriesPath() }])}
        <ul>${rows.map((p) => {
          const price = effectivePrice(p);
          return html`<li><a href="${productPath(id, p.id)}"><bdi>${displayName(p)}</bdi></a>${price === null ? "" : html` ${formatPrice(price, "ILS", LANG)}`}</li>`;
        })}</ul>`,
    });
    for (const product of rows) pages.push(productPage(product, origin));
  }
  return pages;
}

function replaceOnce(source: string, pattern: string | RegExp, value: string): string {
  if (!(typeof pattern === "string" ? source.includes(pattern) : pattern.test(source))) throw new Error(`index.html no longer has ${String(pattern)}`);
  return source.replace(pattern, () => value);
}

function setMeta(source: string, name: string, value: string): string {
  return source.replace(
    new RegExp(`(<meta\\s+(?:name|property)="${name}"\\s+content=")[^"]*"`),
    (_all, start: string) => `${start}${esc(value)}"`
  );
}

const CANONICAL = /<link rel="canonical"[^>]*>/;
const NOINDEX = '<meta name="robots" content="noindex" />';

/** The built index.html filled in for one page. */
export function pageFile(shell: string, page: StaticPage, origin = SITE_ORIGIN): string {
  const url = origin + page.path;
  let out = replaceOnce(shell, /<title>[^<]*<\/title>/, `<title>${esc(page.title)}</title>`);
  out = setMeta(out, "description", page.description);
  for (const site of ["og", "twitter"]) {
    out = setMeta(out, `${site}:title`, page.title);
    out = setMeta(out, `${site}:description`, page.description);
    if (page.image) out = setMeta(out, `${site}:image`, origin + page.image);
  }
  out = setMeta(out, "og:url", url);
  if (page.image) {
    // A product photo is square and not the 1200x630 the site's own picture declares.
    out = out.replace(/\s*<meta property="og:image:(?:width|height)"[^>]*>/g, "");
    out = setMeta(out, "twitter:card", "summary");
  }
  out = replaceOnce(out, CANONICAL, page.hidden ? NOINDEX : `<link rel="canonical" href="${esc(url)}" />`);
  // "<" is escaped so a product name can never close the script element.
  const data = (page.data ?? [])
    .map((d) => `<script type="application/ld+json">${JSON.stringify(d).replace(/</g, "\\u003c")}</script>`)
    .join("");
  if (data) out = replaceOnce(out, "</head>", `${data}</head>`);
  return replaceOnce(out, '<div id="app"></div>', `<div id="app"><main class="static-page">${page.body.value}</main></div>`);
}

/**
 * The empty app, which the Worker serves for /list/<id> and for addresses that
 * do not exist (worker.ts). Neither belongs in search results.
 */
export function appShell(shell: string): string {
  return replaceOnce(shell, CANONICAL, NOINDEX);
}

export function sitemap(pages: StaticPage[], origin = SITE_ORIGIN): string {
  const urls = pages.filter((p) => !p.hidden).map((p) => `  <url><loc>${esc(origin + p.path)}</loc></url>`);
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls.join("\n")}\n</urlset>\n`;
}

/** Retired product ids and the address their product has now, for the Worker's redirect. */
export function movedPages(aliases: Record<string, string>, products: Map<string, Product[]>): Record<string, string> {
  const live = new Map<string, string>();
  for (const [category, rows] of products) {
    if (category !== HIDDEN_CATEGORY) for (const p of rows) live.set(p.id, productPath(category, p.id));
  }
  return Object.fromEntries(
    Object.entries(aliases).flatMap(([old, id]) => {
      const path = live.get(id);
      return path && !live.has(old) ? [[old, path]] : [];
    })
  );
}
