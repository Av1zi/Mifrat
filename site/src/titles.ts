import { t } from "./i18n";
import type { Route } from "./state";
import type { Lang } from "./types";

const OG_LOCALE: Record<Lang, string> = { he: "he_IL", en: "en_US" };

function setMeta(selector: string, attr: "name" | "property", key: string, content: string): void {
  let el = document.head.querySelector<HTMLMetaElement>(selector);
  if (!el) {
    el = document.createElement("meta");
    el.setAttribute(attr, key);
    document.head.append(el);
  }
  el.setAttribute("content", content);
}

/** The full <title>: the page's own name, then the site's. */
export function pageTitle(lang: Lang, page: string): string {
  const brand = lang === "he" ? "מפרט" : "Mifrat";
  return page ? `${page} | ${brand}` : brand;
}

/**
 * The address search engines file the page under, and the one a phone's Share
 * menu sends. A query that only filters or picks is left out; for a build, a
 * comparison or a search it is the page. The price data of the page the visitor
 * landed on goes away with that page.
 */
export function syncCanonical(route: Route): void {
  const own = route.view === "build" || route.view === "compare" || route.view === "search";
  const url = location.origin + location.pathname + (own ? location.search : "");
  const link = document.head.querySelector<HTMLLinkElement>('link[rel="canonical"]');
  if (link?.href === url) return;
  link?.setAttribute("href", url);
  setMeta('meta[property="og:url"]', "property", "og:url", url);
  document.head.querySelectorAll('script[type="application/ld+json"]').forEach((el) => el.remove());
}

/**
 * Single place for tab titles and page metadata. Every route sets its own
 * title and (optionally) description, and the Open Graph / Twitter tags
 * follow, so each page is distinct in the tab, in history and in link
 * previews. The description falls back to the site-wide one.
 */
export function setPageTitle(lang: Lang, page: string, description?: string): void {
  const title = pageTitle(lang, page);
  const desc = description ?? t(lang, "metaDescription");
  document.title = title;
  setMeta('meta[name="description"]', "name", "description", desc);
  setMeta('meta[property="og:title"]', "property", "og:title", title);
  setMeta('meta[property="og:description"]', "property", "og:description", desc);
  setMeta('meta[property="og:locale"]', "property", "og:locale", OG_LOCALE[lang]);
  setMeta('meta[name="twitter:title"]', "name", "twitter:title", title);
  setMeta('meta[name="twitter:description"]', "name", "twitter:description", desc);
}
