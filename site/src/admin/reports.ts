// "Reports" tab: wrong or missing specs and bugs sent by visitors. The text is
// whatever a stranger typed, so links in it are shown in full.

import { attributeLabel, categoryLabel } from "../i18n";
import { type OtherField, type SpecReportInput, type StoredReport } from "../report";
import { productHash } from "../state";
import { html, type Html } from "../ui/html";
import { ago, n } from "./format";
import type { Data } from "./views";

const OTHER_LABELS: Record<OtherField, string> = {
  _price: "Price or store link",
  _name: "Name or category",
  _image: "Picture",
  _other: "Something else",
};

function sourceLink(source: string): Html {
  return /^https?:\/\//i.test(source)
    ? html`<a href="${source}" target="_blank" rel="noopener noreferrer nofollow">${source}</a>`
    : html`${source}`;
}

function specReport(r: SpecReportInput, d: Data): Html {
  const id = d.aliases?.[r.product] ?? r.product;
  const row = d.index?.find(([known]) => known === id);
  const field = OTHER_LABELS[r.field as OtherField] ?? attributeLabel(r.field, "en", r.category);
  const isSpec = !(r.field in OTHER_LABELS);
  return html`<strong><a href="/${productHash(row?.[1] ?? r.category, id)}" target="_blank" rel="noopener noreferrer">${row?.[4] ?? r.product}</a></strong>
    <span class="text-dim">${categoryLabel(r.category, "en")}</span>
    <dl class="report-facts">
      <dt>${field}</dt><dd>${isSpec ? html`<span class="text-dim">${r.shown || "Not listed"}</span>` : ""}${isSpec && r.fix ? " → " : ""}${r.fix ? html`<strong dir="auto">${r.fix}</strong>` : ""}</dd>
      ${r.source ? html`<dt>Source</dt><dd>${sourceLink(r.source)}</dd>` : ""}
      ${r.note ? html`<dt>Note</dt><dd class="report-note" dir="auto">${r.note}</dd>` : ""}
    </dl>`;
}

function reportItem(r: StoredReport, d: Data, now: Date): Html {
  return html`<li class="report-item${r.done ? " is-done" : ""}">
    <div class="report-item__body">
      ${r.kind === "spec"
        ? specReport(r, d)
        : html`<strong>Bug</strong>
          <dl class="report-facts">
            <dt>Note</dt><dd class="report-note" dir="auto">${r.note}</dd>
            <dt>Page</dt><dd>${r.page}</dd>
            <dt>Browser</dt><dd class="text-dim">${r.device}</dd>
          </dl>`}
    </div>
    <div class="report-item__side"><span class="text-dim">${ago(r.at, now)}</span>
      <button type="button" class="btn btn--ghost btn--sm" data-report-id="${r.id}">${r.done ? "Reopen" : "Done"}</button></div>
  </li>`;
}

export function reportsView(d: Data, now: Date): Html {
  const reports = d.reports;
  if (!reports) {
    return html`<section class="panel"><h2 class="panel__title">Visitor reports</h2>
      <p class="panel__lede">Not available here. Reports come from the Worker on the deployed site.</p></section>`;
  }
  const open = reports.filter((r) => !r.done);
  const done = reports.filter((r) => r.done);
  const list = (items: StoredReport[]): Html => html`<ul class="report-list">${items.map((r) => reportItem(r, d, now))}</ul>`;
  return html`<section class="panel">
      <h2 class="panel__title">Visitor reports <span class="text-dim">${n(open.length)}</span></h2>
      <p class="panel__lede">Suggestions from visitors, not checked. Nothing here changes the catalog by itself.</p>
      ${open.length ? list(open) : html`<p>No reports are waiting.</p>`}
    </section>
    ${done.length ? html`<section class="panel"><h2 class="panel__title">Done <span class="text-dim">${n(done.length)}</span></h2>
      <p class="panel__lede">Deleted 90 days after they were marked.</p>${list(done)}</section>` : ""}`;
}
