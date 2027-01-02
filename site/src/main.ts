import "./styles/index.css";
import "@fontsource/ibm-plex-sans-hebrew/400.css";
import "@fontsource/ibm-plex-sans-hebrew/500.css";
import "@fontsource/ibm-plex-sans-hebrew/600.css";
import "@fontsource/ibm-plex-sans-hebrew/700.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import { startActivity } from "./activity";
import { ensureFxRate } from "./format";
import { categoryLabel, categoryTitle, t } from "./i18n";
import { bindGlobalMenuClose, closeMenus, renderShell, syncNav } from "./shell";
import {
  adoptLegacyHash,
  applyStoredTheme,
  getCurrency,
  getLang,
  getRegion,
  navigate,
  parseRoute,
  ROUTE_CHANGE,
  setCurrency,
  setLang,
  setRegion,
  setTheme,
  syncPickContext,
  type Theme,
} from "./state";
import { setPageTitle, syncCanonical } from "./titles";
import type { Currency, Lang } from "./types";
import { mount } from "./ui/html";
import { countThisVisit } from "./visit";
import { bindPickControls } from "./ui/pick";
import { errorState } from "./ui/state";
import { renderAccessibility } from "./views/accessibility";
import { renderBuilder, renderListRoute } from "./views/builder";
import { renderCategories } from "./views/categories";
import { renderCompare } from "./views/compare";
import { renderCategory } from "./views/category";
import { renderCookies } from "./views/cookies";
import { renderDrops } from "./views/drops";
import { renderHome } from "./views/home";
import { renderNotFound } from "./views/notfound";
import { renderPopular } from "./views/popular";
import { renderPrivacy } from "./views/privacy";
import { renderProduct } from "./views/product";
import { renderSaved } from "./views/saved";
import { renderSearch } from "./views/search";
import { renderTerms } from "./views/terms";

let lang: Lang = getLang();
let currency: Currency = getCurrency();
let theme: Theme = applyStoredTheme();
const app = document.getElementById("app")!;
/** The address last drawn: moving to a "#" on the same page is not a new page. */
let drawn = "";

function applyDocumentLang(): void {
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === "he" ? "rtl" : "ltr";
  document
    .querySelector('meta[name="description"]')
    ?.setAttribute("content", t(lang, "metaDescription"));
}

function renderApp(): void {
  applyDocumentLang();
  document.documentElement.dataset.theme = theme;
  renderShell(
    app,
    { lang, currency, region: getRegion(), theme },
    {
      onLang(next) {
        lang = next;
        setLang(lang);
        renderApp();
      },
      onRegion(next) {
        setRegion(next);
        renderApp();
      },
      onCurrency(next) {
        currency = next;
        setCurrency(currency);
        // The FX fetch is opt-in: ILS mode makes zero external requests.
        loadFxRate();
        renderApp();
      },
      onTheme(next) {
        theme = next;
        setTheme(theme);
        renderApp();
      },
    }
  );
  renderRoute();
}

/** Prices show in shekels until the rate arrives, then the page is drawn again in dollars. */
function loadFxRate(): void {
  if (currency !== "USD") return;
  void ensureFxRate().then((arrived) => {
    if (!arrived || currency !== "USD") return;
    const top = window.scrollY;
    renderRoute();
    requestAnimationFrame(() => window.scrollTo({ top }));
  });
}

function routeError(main: HTMLElement, err: unknown): void {
  console.error("[route]", err);
  mount(main, errorState(lang, err));
}

function renderRoute(): void {
  // Each page gets its own container. One that finishes loading after the
  // visitor moved on then draws into a detached element, not over the new page.
  const previous = document.getElementById("main-content")!;
  const main = previous.cloneNode(false) as HTMLElement;
  const focused = document.activeElement === previous;
  previous.replaceWith(main);
  if (focused) main.focus({ preventScroll: true });
  const route = parseRoute();
  drawn = location.pathname + location.search;
  syncCanonical(route);
  syncPickContext(route);
  syncNav();
  const guard = (task: Promise<void> | void): void => {
    if (task) task.catch((err) => routeError(main, err));
  };
  try {
    switch (route.view) {
      case "privacy":
        renderPrivacy(main, lang);
        break;
      case "terms":
        renderTerms(main, lang);
        break;
      case "cookies":
        renderCookies(main, lang);
        break;
      case "accessibility":
        renderAccessibility(main, lang);
        break;
      case "notfound":
        renderNotFound(main, lang, currency);
        break;
      case "compare":
        guard(renderCompare(main, lang, currency, route.ids));
        break;
      case "saved":
        guard(renderSaved(main, lang, currency));
        break;
      case "drops":
        guard(renderDrops(main, lang, currency));
        break;
      case "popular":
        guard(renderPopular(main, lang, currency));
        break;
      case "search":
        guard(renderSearch(main, lang, currency, route.q));
        break;
      case "categories":
        setPageTitle(lang, t(lang, "allCategoriesTitle"), t(lang, "metaCategoriesDesc"));
        guard(renderCategories(main, lang, currency, route.compare));
        break;
      case "home":
        guard(renderHome(main, lang, currency));
        break;
      case "build": {
        const shared = route.listId !== null || route.shared !== null;
        setPageTitle(lang, shared ? t(lang, "sharedBuildTitle") : t(lang, "builderPageTitle"), t(lang, "metaBuilderDesc"));
        guard(
          route.listId
            ? renderListRoute(main, lang, currency, route.listId)
            : renderBuilder(main, lang, currency, route.shared, null)
        );
        break;
      }
      case "product":
        setPageTitle(lang, t(lang, "productPageTitle"));
        guard(renderProduct(main, lang, currency, route.category, route.productId));
        break;
      case "category":
        setPageTitle(lang, categoryTitle(lang, categoryLabel(route.category, lang)));
        guard(renderCategory(main, lang, currency, route.category, route.params));
        break;
    }
  } catch (err) {
    routeError(main, err);
  }
}

bindGlobalMenuClose();
bindPickControls();
document.addEventListener("click", (e) => {
  if ((e.target as HTMLElement).closest('[data-action="reload"]')) location.reload();
});
// Links to our own pages change the address without loading the site again.
// Ctrl-click, middle-click, target and download keep the browser's behaviour.
document.addEventListener("click", (e) => {
  if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  const link = (e.target as Element).closest?.<HTMLAnchorElement>('a[href^="/"]');
  const href = link?.getAttribute("href") ?? "";
  if (!link || href.startsWith("//") || href.startsWith("/admin") || link.target || link.hasAttribute("download")) return;
  e.preventDefault();
  navigate(href);
});
const followHistory = (): void => {
  adoptLegacyHash();
  if (location.pathname + location.search !== drawn) window.dispatchEvent(new Event(ROUTE_CHANGE));
};
window.addEventListener("popstate", followHistory);
// An old "#/" link pasted into an open tab.
window.addEventListener("hashchange", followHistory);
window.addEventListener(ROUTE_CHANGE, () => {
  closeMenus();
  renderRoute();
  // A new page starts at the top (in-page anchors are handled by the views).
  window.scrollTo({ top: 0 });
});

// FX is opt-in: only USD display needs the frankfurter rate, so ILS-default
// visitors make zero third-party requests on load.
adoptLegacyHash();
loadFxRate();
startActivity();
renderApp();
countThisVisit();
