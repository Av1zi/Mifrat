import { canConfirmFit, checkCompatibility, numSpec, type CompatCode, type CompatIssue } from "../../build";
import { formatPrice } from "../../format";
import { compatMessage, compatOkMessage, issuesSummary, partsCount, t, vendorLabel, wattOf } from "../../i18n";
import { icon } from "../../icons";
import { bestRegionOffer, regionPrice } from "../../offers";
import { buildItemCount, getRegion } from "../../state";
import type { Product } from "../../types";
import { html, type Html } from "../../ui/html";
import { vendorDot, vendorKey } from "../../ui/vendor";
import { buildWatts, firstPicks, type BuilderCtx } from "./parts";

type StripLevel = "idle" | "ok" | "warn" | "err";

interface Summary {
  issues: CompatIssue[];
  level: StripLevel;
  watts: number;
  hasParts: boolean;
}

export function summarize(ctx: BuilderCtx): Summary {
  const watts = buildWatts(ctx);
  const picks = firstPicks(ctx);
  const selections = [...ctx.parts].flatMap(([slotId, parts]) => parts.filter((product) => !product.unavailable).map((product) => ({ slotId, product })));
  const hasUnavailable = [...ctx.parts.values()].some((parts) => parts.some((p) => p.unavailable));
  const issues = checkCompatibility(picks, watts, selections);
  const problems = issues.filter((i) => i.level !== "note");
  const hasParts = buildItemCount(ctx.build) > 0;
  const applicable = CHECKS.filter((check) => applies(check, ctx, picks, watts));
  const level: StripLevel = !hasParts || (!applicable.length && !problems.length)
    ? "idle"
    : problems.some((i) => i.level === "err")
      ? "err"
      : problems.length > 0
        ? "warn"
        : !hasUnavailable && applicable.every((check) => canConfirmFit(check.codes[0], picks, ctx.parts)) ? "ok" : "idle";
  return { issues, level, watts, hasParts };
}

const STRIP_ICON = { idle: "shield", ok: "circle-check", warn: "alert", err: "circle-x" } as const;

/** Verdict bar under the share row: compatibility (links to the checks) and the known wattage. */
export function statusMarkup(ctx: BuilderCtx, summary: Summary): Html {
  const { lang } = ctx;
  const { issues, level, watts, hasParts } = summary;
  const errors = issues.filter((i) => i.level === "err").length;
  const message =
    level === "idle"
      ? t(lang, hasParts ? "compatIncomplete" : "compatibilityIdle")
      : level === "ok"
        ? t(lang, "compatStripOk")
        : issuesSummary(lang, errors, issues.filter((i) => i.level === "warn").length);
  const psu = ctx.parts.get("psu")?.[0];
  const capacity = psu ? numSpec(psu, ["wattage_w"]) : null;
  const meterLevel = capacity === null ? "" : watts > capacity ? " meter--err" : watts * 1.2 > capacity ? " meter--warn" : " meter--ok";
  return html`<div class="build-status" role="status">
    <a class="build-status__compat build-status__compat--${level}" href="#compat" data-jump="compat">
      ${icon(STRIP_ICON[level], 18)}<span>${message}</span>${hasParts ? html`<u>${t(lang, "detailsLink")}</u>` : ""}
    </a>
    ${watts > 0
      ? html`<span class="build-status__watts">
          ${icon("bolt", 22)}<span class="build-status__draw"><span>${t(lang, "wattageEstimate")}</span><b class="num" dir="ltr">${watts}W${issues.some((i) => i.code === "powerUnknown") ? "+" : ""}</b></span>
          ${capacity !== null
            ? html`<progress class="meter${meterLevel}" max="${capacity}" value="${Math.min(watts, capacity)}" aria-label="${t(lang, "wattageShort")}"></progress><span class="build-status__of">${wattOf(lang, capacity)}</span>`
            : ""}
        </span>`
      : ""}
  </div>`;
}

/** Which pair of parts each check needs; a check runs only when both are picked. */
const CHECKS: Array<{ codes: CompatCode[]; needs: string[]; key: Parameters<typeof compatOkMessage>[1] }> = [
  { codes: ["socket"], needs: ["cpu", "motherboard"], key: "socket" },
  { codes: ["memoryType", "memoryMax", "memorySlots"], needs: ["memory", "motherboard"], key: "memoryType" },
  { codes: ["memorySpeed"], needs: ["memory", "motherboard"], key: "memorySpeed" },
  { codes: ["m2Slots", "sataPorts", "m2Sata", "driveInterface"], needs: ["storage", "motherboard"], key: "storage" },
  { codes: ["coolerSocket"], needs: ["cpu", "cooler"], key: "coolerSocket" },
  { codes: ["boardForm"], needs: ["motherboard", "case"], key: "boardForm" },
  { codes: ["gpuLength"], needs: ["gpu", "case"], key: "gpuLength" },
  { codes: ["coolerHeight", "radiator"], needs: ["cooler", "case"], key: "coolerFit" },
  { codes: ["psuLow", "psuHeadroom"], needs: ["psu"], key: "psu" },
  { codes: ["psuGpu"], needs: ["psu", "gpu"], key: "psuGpu" },
];

/** A check runs when its parts are picked. Most workstation cards carry no supply advice, so nothing to compare. */
function applies(check: (typeof CHECKS)[number], ctx: BuilderCtx, picks: Record<string, Product>, watts: number): boolean {
  if (!check.needs.every((slot) => picks[slot])) return false;
  if (check.key === "psu") return watts > 0;
  if (check.key === "psuGpu") return (ctx.parts.get("gpu") ?? []).some((p) => numSpec(p, ["recommended_psu_w"]) !== null);
  return true;
}

const ISSUE_ICON = { note: "info", warn: "alert", err: "circle-x" } as const;

function issueRow(lang: BuilderCtx["lang"], issue: CompatIssue): Html {
  return html`<li class="chk chk--${issue.level}">${icon(ISSUE_ICON[issue.level], 18)}<span>${compatMessage(lang, issue)}</span></li>`;
}

/** Every check that could run on the current picks: passed ones in green, findings in amber/red. */
export function checksMarkup(ctx: BuilderCtx, summary: Summary): Html {
  const { lang } = ctx;
  const picks = firstPicks(ctx);
  const rows: Html[] = [];
  let incomplete = [...ctx.parts.values()].some((parts) => parts.some((p) => p.unavailable));
  for (const check of CHECKS) {
    if (!applies(check, ctx, picks, summary.watts)) continue;
    const found = summary.issues.filter((i) => check.codes.includes(i.code));
    if (!found.length && !canConfirmFit(check.codes[0], picks, ctx.parts)) {
      incomplete = true;
      continue;
    }
    if (found.length === 0) {
      rows.push(html`<li class="chk chk--ok">${icon("circle-check", 18)}<span>${compatOkMessage(lang, check.key, picks, summary.watts)}</span></li>`);
    } else {
      rows.push(...found.map((issue) => issueRow(lang, issue)));
    }
  }
  const covered = new Set(CHECKS.flatMap((check) => check.codes));
  rows.push(...summary.issues.filter((issue) => !covered.has(issue.code)).map((issue) => issueRow(lang, issue)));
  return html`<section class="card build-card" id="compat">
    <h2 class="card__title">${t(lang, "compatChecksTitle")}</h2>
    ${rows.length > 0
      ? html`<ul class="chk-list">${rows}</ul>`
      : incomplete ? "" : html`<p class="build-card__empty">${t(lang, "compatChecksEmpty")}</p>`}
    ${incomplete ? html`<p class="fineprint">${t(lang, "compatIncomplete")}</p>` : ""}
    ${summary.watts > 0 ? html`<p class="fineprint"><b>${t(lang, "wattageNoteTitle")}</b> ${t(lang, "wattageNote")}</p>` : ""}
    <p class="fineprint"><b>${t(lang, "compatNoteTitle")}</b> ${t(lang, "compatNoteBody")}</p>
  </section>`;
}

/** Where the money goes: each part bought at its cheapest store, grouped by store. */
export function splitMarkup(ctx: BuilderCtx): Html {
  const { lang, currency } = ctx;
  const groups = new Map<string, { vendor: string; total: number; count: number }>();
  const region = getRegion();
  for (const product of [...ctx.parts.values()].flat() as Product[]) {
    const offer = bestRegionOffer(product, region);
    const price = regionPrice(product, region);
    if (!offer || price === null) continue;
    const key = vendorKey(offer.vendor);
    const g = groups.get(key) ?? { vendor: offer.vendor, total: 0, count: 0 };
    g.total += price;
    g.count += 1;
    groups.set(key, g);
  }
  const list = [...groups.entries()].sort((a, b) => b[1].total - a[1].total);
  const sum = list.reduce((n, [, g]) => n + g.total, 0);
  return html`<section class="card build-card" id="split">
    <h2 class="card__title">${t(lang, "splitTitle")}</h2>
    ${list.length === 0
      ? html`<p class="build-card__empty">${t(lang, "splitEmpty")}</p>`
      : html`<div class="split-bar" aria-hidden="true">${list.map(
          ([key, g]) => html`<span class="split-bar__seg split-bar__seg--${key}" style="width: ${((g.total / sum) * 100).toFixed(1)}%"></span>`
        )}</div>
        <ul class="split-list">${list.map(
          ([, g]) => html`<li>${vendorDot(g.vendor)}<b>${vendorLabel(g.vendor)}</b><span>${partsCount(lang, g.count)}</span><span class="split-list__sum">${formatPrice(g.total, currency, lang)}</span></li>`
        )}</ul>
        <p class="fineprint">${t(lang, "splitNote")}</p>`}
  </section>`;
}
