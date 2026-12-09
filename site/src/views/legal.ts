import { CONTACT_EMAIL, CONTACT_MAILTO } from "../contact";
import type { Lang } from "../types";
import { card } from "../ui/card";
import { html, mount, raw } from "../ui/html";
import { pageHero } from "../ui/pageHero";

export const legalContact = `<a href="${CONTACT_MAILTO}"><bdi dir="ltr">${CONTACT_EMAIL}</bdi></a>`;

/** Shared frame for policy pages. `body` is trusted static markup. */
export function renderLegalPage(
  container: HTMLElement,
  lang: Lang,
  title: string,
  subtitle: string,
  body: string
): void {
  mount(
    container,
    html`${pageHero({ lang, crumbs: [{ label: title }], title, sub: subtitle })}
      <div class="narrow">${card(html`${raw(body)}`, { className: "prose", tag: "article" })}</div>`
  );
}
