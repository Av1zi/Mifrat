import { loadCategory, loadMeta } from "../api";
import { BUILD_SLOTS } from "../build";
import { formatPrice } from "../format";
import { popularBasis, popularShare, t } from "../i18n";
import { icon } from "../icons";
import { regionPrice } from "../offers";
import { loadPopular, mergeAliases, MIN_BUILDS_TO_RANK, type PopularData } from "../popular";
import { getRegion, privacyHash, productHash } from "../state";
import { setPageTitle } from "../titles";
import type { Currency, Lang, Product } from "../types";
import { emptyBox } from "../ui/emptyBox";
import { html, mount, type Html } from "../ui/html";
import { pageHero } from "../ui/pageHero";
import { errorState, loadingState } from "../ui/state";
import { bindThumbs, initialsOf, thumb } from "../ui/thumb";
import { displayName } from "../utils";

const SHOWN = 15;
const SLOTS = BUILD_SLOTS.filter((s) => s.id !== "extras");

interface Ranked {
  product: Product;
  builds: number;
}

async function rank(data: PopularData, slotId: string): Promise<Ranked[]> {
  const slot = SLOTS.find((s) => s.id === slotId)!;
  const parts = data.slots[slotId]?.parts ?? [];
  if (parts.length === 0) return [];
  const [aliases, ...lists] = await Promise.all([
    loadMeta().then((meta) => meta.pid_aliases ?? {}),
    ...slot.categories.map((id) => loadCategory(id)),
  ]);
  const products = new Map(lists.flat().map((p) => [p.id, p]));
  const successor = new Map(
    parts
      .filter((p) => !products.has(p.id) && aliases[p.id])
      .map((p) => [p.id, aliases[p.id]!])
  );
  return mergeAliases(parts, successor)
    .flatMap(({ id, builds }) => {
      const product = products.get(id);
      return product ? [{ product, builds }] : [];
    })
    .slice(0, SHOWN);
}

function row(item: Ranked, position: number, total: number, lang: Lang, currency: Currency): Html {
  const { product, builds } = item;
  const name = displayName(product);
  const share = Math.min(100, Math.round((100 * builds) / total));
  const price = regionPrice(product, getRegion());
  return html`<li class="pop-row">
    <span class="pop-row__rank" aria-hidden="true">${position}</span>
    ${thumb(product.thumb ?? product.image, initialsOf(product.brand, product.name), "md")}
    <div class="pop-row__main">
      <a class="pop-row__name" href="${productHash(product.category, product.id)}" dir="auto"
        >${name}</a
      >
      <span class="pop-row__bar" aria-hidden="true"><span style="width: ${share}%"></span></span>
      <span class="pop-row__share">${popularShare(lang, share, builds)}</span>
    </div>
    <span class="pop-row__price">${price === null ? "" : formatPrice(price, currency, lang)}</span>
  </li>`;
}

/** #/popular: the parts used in the most shared builds, by builder slot. */
export async function renderPopular(
  container: HTMLElement,
  lang: Lang,
  currency: Currency
): Promise<void> {
  setPageTitle(lang, t(lang, "popularTitle"), t(lang, "popularSub"));
  const hero = pageHero({
    lang,
    crumbs: [{ label: t(lang, "popularTitle") }],
    title: t(lang, "popularTitle"),
    sub: t(lang, "popularSub"),
  });
  // Everything renders into this element, so work that finishes after the
  // visitor left for another page writes to a detached node.
  mount(container, html`<div class="contents" data-popular>${hero}${loadingState(lang)}</div>`);
  const root = container.querySelector<HTMLElement>("[data-popular]")!;

  let data: PopularData;
  try {
    data = await loadPopular();
  } catch (err) {
    mount(root, html`${hero}${errorState(lang, err)}`);
    return;
  }

  let slotId = "cpu";
  const draw = async (): Promise<void> => {
    const wanted = slotId;
    const total = data.slots[wanted]?.builds ?? 0;
    let body: Html;
    try {
      const ranked = total >= MIN_BUILDS_TO_RANK ? await rank(data, wanted) : [];
      body =
        ranked.length > 0
          ? html`<p class="drops-count" role="status">${popularBasis(lang, total)}</p>
              <ol class="pop-list">
                ${ranked.map((item, i) => row(item, i + 1, total, lang, currency))}
              </ol>`
          : emptyBox({
              icon: "chart",
              title: t(lang, "popularEmpty"),
              body: t(lang, "popularEmptyBody"),
              actions: html`<a class="btn btn--primary" href="#/build"
                >${icon("wrench", 15)}${t(lang, "builderNav")}</a
              >`,
            });
    } catch (err) {
      body = errorState(lang, err);
    }
    // Another category was opened while this one loaded.
    if (wanted !== slotId) return;
    mount(
      root,
      html`${hero}
        <div class="chip-row pop-tabs" role="group" aria-label="${t(lang, "filterByCategory")}">
          ${SLOTS.map(
            (s) =>
              html`<button
                type="button"
                class="pill"
                data-slot="${s.id}"
                aria-pressed="${s.id === wanted ? "true" : "false"}"
              >
                ${s.label[lang]}
              </button>`
          )}
        </div>
        ${body}
        <p class="pop-note">
          ${t(lang, "popularNote")} <a href="${privacyHash()}">${t(lang, "privacyTitle")}</a>
        </p>`
    );
    bindThumbs(root);
  };
  root.addEventListener("click", (e) => {
    const next = (e.target as HTMLElement).closest<HTMLElement>("[data-slot]")?.dataset.slot;
    if (!next || next === slotId) return;
    slotId = next;
    void draw().then(() =>
      root.querySelector<HTMLElement>(`[data-slot="${CSS.escape(next)}"]`)?.focus()
    );
  });
  await draw();
}
