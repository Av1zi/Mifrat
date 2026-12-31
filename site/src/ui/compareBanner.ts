import { t } from "../i18n";
import type { Lang } from "../types";
import { html, type Html } from "./html";

/** Says that the page is being used to pick parts to compare; `exitHref` is the same page without that mode. */
export function compareBanner(lang: Lang, hint: string, exitHref: string): Html {
  return html`<div class="pick-banner">
    <span class="pick-banner__label">${t(lang, "comparePicking")}</span>
    <span>${hint}</span>
    <a class="pick-banner__cancel" href="${exitHref}">${t(lang, "cancel")}</a>
  </div>`;
}
