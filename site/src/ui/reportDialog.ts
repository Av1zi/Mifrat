import { CONTACT_EMAIL, CONTACT_MAILTO } from "../contact";
import { attributeLabel, specGroupLabel, t } from "../i18n";
import { API_TIMEOUT_MS } from "../lists";
import { icon } from "../icons";
import { OTHER_FIELDS, REPORT_LIMITS, type OtherField, type ReportInput } from "../report";
import { displaySpecFields, formatSpecValue, specApplies, specUnit, specValue } from "../specs";
import { getRegion, privacyPath, ROUTE_CHANGE } from "../state";
import type { Lang, Product } from "../types";
import { displayName } from "../utils";
import { button } from "./button";
import { html, mount, type Html } from "./html";

const OTHER_LABELS = {
  _price: "reportFieldPrice",
  _name: "reportFieldName",
  _image: "reportFieldImage",
  _other: "reportFieldOther",
} as const satisfies Record<OtherField, string>;

function actions(lang: Lang): Html {
  return html`<p class="report__error" role="alert" data-role="report-error" hidden></p>
    <div class="confirm__actions">
      ${button({ label: t(lang, "cancel"), data: { role: "report-close" } })}
      <button type="submit" class="btn btn--primary btn--md">${t(lang, "reportSend")}</button>
    </div>`;
}

function noteField(lang: Lang, label: string, hint: string, required: boolean): Html {
  return html`<label class="report__field"><span>${label}</span>
    <textarea class="input report__note" name="note" rows="4" maxlength="${REPORT_LIMITS.note}" placeholder="${hint}"${required ? html` required` : ""}></textarea>
  </label>
  <p class="report__hint">${t(lang, "reportPrivate")} <a href="${privacyPath()}">${t(lang, "privacyTitle")}</a></p>`;
}

/**
 * One dialog for both reports. `read` turns the form into the report; the form
 * stays open with its text until the server has accepted it.
 */
function openReport(lang: Lang, title: string, body: Html, read: (form: FormData) => ReportInput): HTMLDialogElement {
  const dialog = document.createElement("dialog");
  dialog.className = "confirm report";
  dialog.setAttribute("aria-labelledby", "report-title");
  dialog.innerHTML = html`<form class="confirm__in">
    <h2 id="report-title">${title}</h2>
    ${body}
    ${actions(lang)}
  </form>`.value;
  document.body.append(dialog);
  const opener = document.activeElement as HTMLElement | null;
  const form = dialog.querySelector("form")!;
  const error = dialog.querySelector<HTMLElement>('[data-role="report-error"]')!;
  const send = dialog.querySelector<HTMLButtonElement>('[type="submit"]')!;
  const leave = (): void => dialog.close();
  window.addEventListener(ROUTE_CHANGE, leave);
  dialog.addEventListener("click", (e) => {
    // A click outside does not close it: that would throw away typed text.
    if ((e.target as HTMLElement).closest('[data-role="report-close"]')) dialog.close();
  });
  dialog.addEventListener("close", () => {
    window.removeEventListener(ROUTE_CHANGE, leave);
    dialog.remove();
    if (opener?.isConnected) opener.focus();
  });
  const fail = (message: Html): void => {
    mount(error, message);
    error.hidden = false;
  };
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (send.disabled) return;
    const report = read(new FormData(form));
    error.hidden = true;
    if (report.kind === "spec" && !report.fix && !report.note) {
      fail(html`${t(lang, "reportNeedsDetail")}`);
      form.querySelector<HTMLElement>('[name="fix"]')?.focus();
      return;
    }
    send.disabled = true;
    void sendReport(report).then((sent) => {
      if (sent) {
        mount(form, html`<h2 id="report-title">${t(lang, "reportThanks")}</h2>
          <p role="status">${t(lang, report.kind === "spec" ? "reportThanksSpec" : "reportThanksBug")}</p>
          <div class="confirm__actions">${button({ label: t(lang, "reportClose"), variant: "primary", data: { role: "report-close" } })}</div>`);
        form.querySelector<HTMLElement>("button")?.focus();
        return;
      }
      send.disabled = false;
      fail(html`${t(lang, "reportFailed")} <a href="${CONTACT_MAILTO}"><bdi dir="ltr">${CONTACT_EMAIL}</bdi></a>`);
    });
  });
  dialog.showModal();
  return dialog;
}

async function sendReport(report: ReportInput): Promise<boolean> {
  try {
    const res = await fetch("/api/report", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(report),
      // A stalled connection ends as a failure, so the form can be sent again.
      signal: AbortSignal.timeout(API_TIMEOUT_MS),
    });
    return res.ok;
  } catch {
    return false;
  }
}

/** Wrong or missing information about a part. `field` preselects a spec row. */
export function reportSpec(product: Product, lang: Lang, field = ""): void {
  const fields = displaySpecFields(product.category).filter((f) => specApplies(product, f));
  const groups = [...new Set(fields.map((f) => f.group))];
  const shownFor = (name: string): string => formatSpecValue(specValue(product, name), lang).slice(0, REPORT_LIMITS.shown);
  const option = (value: string, label: string): Html =>
    html`<option value="${value}"${value === field ? html` selected` : ""}>${label}</option>`;
  const dialog = openReport(
    lang,
    t(lang, "reportSpecTitle"),
    html`<p><bdi>${displayName(product)}</bdi></p>
      <label class="report__field"><span>${t(lang, "reportWhich")}</span>
        <select class="select" name="field" required>
          <option value="">${t(lang, "reportPick")}</option>
          ${groups.map((group) => html`<optgroup label="${specGroupLabel(group, lang)}">
            ${fields.filter((f) => f.group === group).map((f) => option(f.name, attributeLabel(f.name, lang, product.category)))}
          </optgroup>`)}
          <optgroup label="${t(lang, "reportNotSpec")}">${OTHER_FIELDS.map((f) => option(f, t(lang, OTHER_LABELS[f])))}</optgroup>
        </select>
      </label>
      <p class="report__shown" data-role="report-shown" hidden></p>
      <label class="report__field"><span data-role="report-fix"></span>
        <input class="input" name="fix" dir="auto" autocomplete="off" maxlength="${REPORT_LIMITS.fix}">
      </label>
      <label class="report__field"><span>${t(lang, "reportSource")}</span>
        <input class="input" name="source" dir="ltr" inputmode="url" autocomplete="off" maxlength="${REPORT_LIMITS.source}" placeholder="https://">
      </label>
      ${noteField(lang, t(lang, "reportNote"), "", false)}`,
    (form) => {
      const name = String(form.get("field"));
      return {
        kind: "spec",
        product: product.id,
        category: product.category,
        field: name,
        shown: shownFor(name),
        fix: String(form.get("fix")).trim(),
        source: String(form.get("source")).trim(),
        note: String(form.get("note")).trim(),
      };
    }
  );
  const select = dialog.querySelector<HTMLSelectElement>('[name="field"]')!;
  const shown = dialog.querySelector<HTMLElement>('[data-role="report-shown"]')!;
  const fixLabel = dialog.querySelector<HTMLElement>('[data-role="report-fix"]')!;
  const sync = (): void => {
    const isSpec = select.value !== "" && !select.value.startsWith("_");
    const value = isSpec ? shownFor(select.value) : "";
    const unit = isSpec ? specUnit(select.value) : "";
    shown.hidden = !isSpec;
    mount(shown, html`${t(lang, "reportShown")} <b><bdi>${value || t(lang, "notListed")}</bdi></b>`);
    mount(fixLabel, html`${t(lang, "reportFix")}${unit ? html` (<bdi>${unit}</bdi>)` : ""}`);
  };
  select.addEventListener("change", sync);
  sync();
  // The spec is already chosen: start at the value.
  if (field) dialog.querySelector<HTMLElement>('[name="fix"]')?.focus();
}

/** Something on the site does not work. The form names the details sent with it. */
export function reportBug(lang: Lang): void {
  const page = `${location.pathname}${location.search}`.slice(0, REPORT_LIMITS.page);
  const device = [
    `${window.innerWidth}x${window.innerHeight}`,
    lang,
    getRegion(),
    document.documentElement.dataset.theme ?? "",
    navigator.userAgent,
  ]
    .join(" · ")
    .slice(0, REPORT_LIMITS.device);
  openReport(
    lang,
    t(lang, "reportBugTitle"),
    html`${noteField(lang, t(lang, "reportBugWhat"), t(lang, "reportBugHint"), true)}
      <details class="report__sent"><summary>${t(lang, "reportBugSent")}</summary>
        <p dir="ltr">${page}</p><p dir="ltr">${device}</p>
      </details>`,
    (form) => ({ kind: "bug", note: String(form.get("note")).trim(), page, device })
  );
}

/** The small flag beside one spec row. */
export function specFlag(field: string, label: string, lang: Lang): Html {
  const text = `${t(lang, "reportRow")}: ${label}`;
  return html`<button type="button" class="spec-flag" data-report-spec="${field}" aria-label="${text}" title="${text}">${icon("flag", 14)}</button>`;
}
