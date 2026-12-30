import schedule from "../../../scraper/ksp_schedule.json";
import type { Lang, SiteMeta } from "../types";
import { t } from "../i18n";
import { icon } from "../icons";
import { readItem, writeItem } from "../storage";
import { html, type Html } from "./html";

export function kspNotice(
  lang: Lang,
  meta?: Pick<SiteMeta, "vendor_updated_at" | "skipped_vendors">,
  now = new Date()
): Html {
  const updatedAt = Date.parse(meta?.vendor_updated_at?.ksp ?? "");
  const resumeAfter = Date.parse(schedule.resume_after);
  if (!schedule.notice || updatedAt >= resumeAfter) return html``;

  const he = lang === "he";
  const date = new Intl.DateTimeFormat(he ? "he-IL" : "en-GB", {
    timeZone: "Asia/Jerusalem", day: "numeric", month: "short",
  });
  const message = [he ? "עדכוני המחירים של KSP מופסקים זמנית." : "KSP price updates are temporarily paused."];
  if (now.getTime() < resumeAfter) {
    const next = date.format(resumeAfter);
    message.push(he ? `ניסיון חידוש מתוכנן ל־${next}.` : `A restart is planned for ${next}.`);
  }
  if (meta?.skipped_vendors?.includes("ksp")) {
    message.push(he ? "מחירי KSP אינם זמינים כרגע." : "KSP prices are currently unavailable.");
  } else if (Number.isFinite(updatedAt)) {
    const last = date.format(updatedAt);
    message.push(he ? `עדכון מחיר אחרון: ${last}. ייתכן שהמחירים השתנו.` : `Last price update: ${last}. Prices may have changed.`);
  } else {
    message.push(he ? "מחירים קודמים עשויים להיות לא מעודכנים." : "Previous prices may be out of date.");
  }
  return html`<aside class="vendor-notice" aria-label="KSP"><div class="bleed__inner">${message.join(" ")}</div></aside>`;
}

/** A skipped source has no valid offer to display; never substitute the old price. */
export function yahavNotice(lang: Lang, meta?: Pick<SiteMeta, "skipped_vendors">): Html {
  if (!meta?.skipped_vendors?.includes("yahav")) return html``;
  const message = lang === "he" ? "מחירי YahavPC אינם זמינים כרגע." : "YahavPC prices are currently unavailable.";
  return html`<aside class="vendor-notice" aria-label="YahavPC"><div class="bleed__inner">${message}</div></aside>`;
}

const DISMISSED_KEY = "mifrat:notice";

type NoticeMeta = Pick<SiteMeta, "vendor_updated_at" | "skipped_vendors">;

/** What the strip is about. A dismissal holds until this changes, such as another store dropping out. */
function noticeKey(meta: NoticeMeta): string {
  const skipped = (meta.skipped_vendors ?? []).filter((id) => id === "ksp" || id === "yahav").sort();
  return [schedule.resume_after, ...skipped].join("|");
}

export function dismissNotice(key: string): void {
  writeItem(DISMISSED_KEY, key);
}

/** Every store notice as one strip with one dismiss button; empty when dismissed. */
export function vendorNotices(lang: Lang, meta?: NoticeMeta): Html {
  const dismissed = readItem(DISMISSED_KEY);
  // Until the catalog info loads there is no telling whether a dismissal still holds.
  if (!meta) return dismissed === null ? kspNotice(lang) : html``;
  const key = noticeKey(meta);
  if (dismissed === key) return html``;
  // Both simply missing: one short line instead of two. A planned restart date keeps its own line.
  const both = ["ksp", "yahav"].every((id) => meta.skipped_vendors?.includes(id)) && Date.parse(schedule.resume_after) <= Date.now();
  const lines = both
    ? html`<aside class="vendor-notice" aria-label="KSP, YahavPC"><div class="bleed__inner">${lang === "he" ? "מחירי KSP ו־YahavPC אינם זמינים כרגע." : "KSP and YahavPC prices are currently unavailable."}</div></aside>`
    : html`${kspNotice(lang, meta)}${yahavNotice(lang, meta)}`;
  if (lines.value === "") return html``;
  return html`<div class="vendor-notices">${lines}<div class="bleed__inner vendor-notices__bar"><button type="button" class="vendor-notices__close" data-dismiss-notice="${key}" aria-label="${t(lang, "noticeDismiss")}" title="${t(lang, "noticeDismiss")}">${icon("close", 16)}</button></div></div>`;
}
