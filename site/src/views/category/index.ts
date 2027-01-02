import { loadCategory } from "../../api";
import { BUILD_SLOTS, isProductCompatibleWithBuild, slotForCategory } from "../../build";
import { categoryLabel, categoryMetaDesc, categoryTitle, HIDDEN_CATEGORY, t } from "../../i18n";
import { pageHero } from "../../ui/pageHero";
import { icon } from "../../icons";
import {
  categoriesPath,
  categoryPath,
  getListView,
  getPickBaseBuild,
  getStoredBuild,
  productPath,
  redirect,
  replaceRoute,
  ROUTE_CHANGE,
  type CategoryParams,
} from "../../state";
import { loadSignals } from "../../signals";
import { setPageTitle } from "../../titles";
import type { Currency, Lang, Product } from "../../types";
import { button } from "../../ui/button";
import { compareBanner } from "../../ui/compareBanner";
import { html, mount } from "../../ui/html";
import { errorState, loadingState } from "../../ui/state";
import { pickColumns } from "./columns";
import {
  computeFilterable,
  computeRanges,
  currentList,
  loadBuildParts,
  type CategoryActions,
  type CategoryCtx,
} from "./data";
import {
  applyImpliedFilters,
  bindActiveChips,
  bindFilters,
  clearAllFilters,
  filtersMarkup,
  refreshRailStates,
} from "./filters";
import { bindMobileSheet } from "./mobileSheet";
import { pickBannerMarkup } from "./picker";
import { bindList, fitColumns, pagerMarkup, renderList } from "./table";
import { bindStickyControls, bindToolbar, buildCardMarkup, toolbarMarkup, updateResultsBar } from "./toolbar";

export async function renderCategory(
  container: HTMLElement,
  lang: Lang,
  currency: Currency,
  category: string,
  params: CategoryParams
): Promise<void> {
  // Old links to the hidden review bucket land on the category list.
  if (category === HIDDEN_CATEGORY) {
    redirect(categoriesPath());
    return;
  }
  mount(container, loadingState(lang));

  let all: Product[];
  try {
    all = await loadCategory(category);
  } catch (err) {
    mount(container, errorState(lang, err));
    return;
  }
  // The visitor left while this loaded: the title and address are not ours now.
  if (!container.isConnected) return;

  // Legacy ?p=<id> links (from before per-product pages) go to the product page.
  if (!params.pick && params.productId) {
    const product = all.find((p) => p.id === params.productId);
    if (product) {
      redirect(productPath(category, product.id));
      return;
    }
  }

  setPageTitle(lang, categoryTitle(lang, categoryLabel(category, lang)), categoryMetaDesc(lang, categoryLabel(category, lang), all.length));

  const pickSlot = params.pick ? BUILD_SLOTS.find((s) => s.id === params.pick) ?? null : null;
  const storedBuild = pickSlot ? getPickBaseBuild() : getStoredBuild();
  const build = await loadBuildParts(storedBuild);
  if (!container.isConnected) return;
  const targetSlotId = pickSlot?.id ?? slotForCategory(category)?.id ?? null;

  const products = all;
  const available = pickSlot
    ? all.filter((p) => isProductCompatibleWithBuild(p, pickSlot.id, build.first, build.items))
    : all;

  // An explicit sort from the URL is respected; otherwise searching ranks by relevance.
  const sortTouched = params.sort !== "price_asc" && params.sort !== "relevance";
  if (!sortTouched && params.q.trim()) params.sort = "relevance";

  const ctx: CategoryCtx = {
    container,
    lang,
    currency,
    category,
    params,
    products,
    byId: new Map(products.map((p) => [p.id, p])),
    pickSlot,
    hiddenIncompatible: all.length - available.length,
    storedBuild,
    build,
    targetSlotId,
    // The compat filter starts on when there is something to be compatible with.
    compatOn: build.items.length > 0 && targetSlotId !== null,
    compatAutoKeys: new Set(),
    query: params.q,
    sortTouched,
    view: getListView(),
    page: 0,
    filterable: computeFilterable(products, category),
    ranges: computeRanges(products, category, computeFilterable(products, category)),
    columns: pickColumns(products, category),
    signals: new Map(),
  };

  const label = categoryLabel(category, lang);
  mount(
    container,
    html`
    ${pageHero({
      lang,
      crumbs: [
        { label: t(lang, "allCategoriesTitle"), href: categoriesPath(params.compare) },
        { label, href: pickSlot ? categoryPath(category) : undefined },
      ],
      title: pickSlot ? pickSlot.choose[lang] : label,
      sub: pickSlot ? t(lang, "pickHeroSub") : categoryMetaDesc(lang, label, all.length),
    })}
    ${pickBannerMarkup(ctx)}
    ${params.compare ? compareBanner(lang, t(lang, "comparePickHint"), categoryPath(category)) : ""}
    <div class="catalog">
      <div class="sheet-backdrop" data-role="backdrop" hidden></div>
      <aside class="sheet rail" id="filter-rail" aria-label="${t(lang, "filtersHeading")}">
        <div class="sheet__head">
          <span class="sheet__title">${t(lang, "filtersHeading")}</span>
          ${button({ label: t(lang, "close"), icon: icon("close", 18), variant: "ghost", size: "sm", iconOnly: true, data: { role: "filters-close" } })}
        </div>
        <div class="sheet__body">
          ${buildCardMarkup(ctx)}
          <section class="card rail-card">
            <header class="rail-card__head">
              <span>${t(lang, "filtersHeading")}</span>
              <button type="button" class="link-btn" data-role="rail-clear">${t(lang, "resetLabel")}</button>
            </header>
            <details class="acc" open>
              <summary>${t(lang, "availability")}</summary>
              <div class="acc__body"><label class="check"><input type="checkbox" data-role="stock"${ctx.params.stockOnly ? html` checked` : ""}>${t(lang, "inStockOnly")}</label></div>
            </details>
            <div data-role="rail-body"></div>
          </section>
        </div>
        <div class="sheet__foot">
          ${button({ label: t(lang, "clearFilters"), data: { role: "sheet-clear" } })}
          ${button({ label: t(lang, "filtersShowResults"), variant: "primary", data: { role: "filters-apply" } })}
        </div>
      </aside>
      <div class="catalog__main">
        ${toolbarMarkup(ctx)}
        <div class="list" data-role="list"></div>
        <nav class="pager" data-role="pager" aria-label="${t(lang, "pagesLabel")}"></nav>
        <div class="visually-hidden" data-role="status" role="status" aria-live="polite"></div>
      </div>
    </div>`
  );

  const listEl = container.querySelector<HTMLElement>('[data-role="list"]')!;
  const pagerEl = container.querySelector<HTMLElement>('[data-role="pager"]')!;
  const railBody = container.querySelector<HTMLElement>('[data-role="rail-body"]')!;

  // The scan table needs room: below this list width (phones, narrow
  // windows beside the rail) the card rows are used whatever the toggle says.
  const TABLE_MIN = 720;
  const tableFits = (): boolean => listEl.clientWidth >= TABLE_MIN;
  let lastFits = tableFits();

  const actions: CategoryActions = {
    update() {
      ctx.page = 0;
      // Keep automatic constraints out of shared URLs. Recompute them from
      // the current build so turning compatibility off also works on reload.
      const filters = { ...ctx.params.filters };
      for (const key of ctx.compatAutoKeys) delete filters[key];
      replaceRoute(categoryPath(category, { ...ctx.params, q: ctx.query, filters }));
      refreshRailStates(ctx);
      actions.redrawList();
    },
    redrawList() {
      const filtered = currentList(ctx);
      updateResultsBar(ctx, filtered);
      lastFits = tableFits();
      renderList(ctx, listEl, filtered, lastFits);
      // The view toggle only means something where the table fits.
      const toggle = container.querySelector<HTMLElement>(".toolbar__view");
      if (toggle) toggle.hidden = !lastFits;
      mount(pagerEl, pagerMarkup(ctx, filtered.length));
      observer.disconnect();
      const sentinel = pagerEl.querySelector('[data-role="sentinel"]');
      if (sentinel) observer.observe(sentinel);
    },
    rebuildRail() {
      const openStates = Array.from(railBody.querySelectorAll("details")).map((d) => d.open);
      applyImpliedFilters(ctx);
      mount(railBody, filtersMarkup(ctx));
      railBody.querySelectorAll("details").forEach((d, i) => {
        if (openStates[i] !== undefined) d.open = openStates[i];
      });
      bindFilters(ctx, actions);
    },
    openSheet(open) {
      sheet.open(open);
    },
  };

  const sheet = bindMobileSheet(container);
  // Scrolling near the end of the list reveals the next batch. The observer
  // does the work; the scroll check backs it up where observers are throttled.
  const loadMore = (): void => {
    ctx.page += 1;
    actions.redrawList();
  };
  const observer = new IntersectionObserver(
    (entries) => {
      if (entries.some((e) => e.isIntersecting)) loadMore();
    },
    { rootMargin: "600px" }
  );
  const onScroll = (): void => {
    const sentinel = pagerEl.querySelector('[data-role="sentinel"]');
    if (sentinel && sentinel.getBoundingClientRect().top < window.innerHeight + 600) loadMore();
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  const resize = new ResizeObserver(() => {
    if (tableFits() !== lastFits) actions.redrawList();
    else fitColumns(listEl);
  });
  resize.observe(listEl);

  bindToolbar(ctx, actions);
  const unbindSticky = bindStickyControls(container);
  bindList(ctx, listEl, actions);
  bindActiveChips(ctx, actions);
  for (const role of ["sheet-clear", "rail-clear"]) {
    container.querySelector(`[data-role="${role}"]`)!.addEventListener("click", () => clearAllFilters(ctx, actions));
  }

  actions.rebuildRail();
  actions.redrawList();
  // Text is wider or narrower once the web font replaces the fallback.
  void document.fonts?.ready.then(() => fitColumns(listEl));

  // Price-drop badges arrive after the first paint; a missing history file just means none.
  void loadSignals(category).then((signals) => {
    if (signals.size === 0 || !listEl.isConnected) return;
    ctx.signals = signals;
    actions.redrawList();
  });

  // Leaving the route releases the listeners and the scroll lock.
  window.addEventListener(
    ROUTE_CHANGE,
    () => {
      resize.disconnect();
      observer.disconnect();
      window.removeEventListener("scroll", onScroll);
      unbindSticky();
      sheet.dispose();
    },
    { once: true }
  );
}
