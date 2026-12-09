import { BUILD_SLOTS } from "../../build";
import { t } from "../../i18n";
import { icon } from "../../icons";
import { canonicalizeListBuild, createListLink, listUrl } from "../../lists";
import { findSavedBuild, saveBuild } from "../../savedBuilds";
import { appUrl, buildHash, buildItemCount, type BuildMap } from "../../state";
import { button } from "../../ui/button";
import { html, type Html } from "../../ui/html";
import { exportLines, type BuilderCtx } from "./parts";

const SLOT_ORDER = BUILD_SLOTS.map((slot) => slot.id);

/** Short links already known this session, by share key: an unchanged build is never POSTed again. */
const knownLinks = new Map<string, string>();

/** Explicit requests for the same build share one pending POST. */
const inflight = new Map<string, Promise<string>>();

/** The Worker's dedup key: slot order, id order and repeats do not change the link. */
function shareKey(build: BuildMap): string {
  return JSON.stringify(canonicalizeListBuild(build, SLOT_ORDER));
}

/** Records the short link a build is already stored under (an opened /list link). */
export function rememberShortLink(build: BuildMap, id: string): void {
  knownLinks.set(shareKey(build), listUrl(id));
}

function shortLinkFor(key: string, build: BuildMap): Promise<string> {
  const known = knownLinks.get(key);
  if (known) return Promise.resolve(known);
  let request = inflight.get(key);
  if (!request) {
    request = createListLink(build).then((id) => {
      const url = listUrl(id);
      knownLinks.set(key, url);
      return url;
    });
    const settle = (): void => void inflight.delete(key);
    request.then(settle, settle);
    inflight.set(key, request);
  }
  return request;
}

export function shareCard(ctx: BuilderCtx): Html {
  const { lang, build } = ctx;
  const longUrl = `${appUrl()}${buildHash(build)}`;
  const shortUrl = knownLinks.get(shareKey(build));
  const empty = buildItemCount(build) === 0;
  const saved = !empty && findSavedBuild(build) !== undefined;
  return html`<div class="build-share">
      <label class="search-field build-share__link">
        ${icon("link", 16)}
        <input class="ltr" data-role="share-link" type="text" readonly value="${shortUrl ?? longUrl}" aria-label="${t(lang, "shareLinkAria")}">
      </label>
      ${button({ label: t(lang, "copyLink"), icon: icon("copy", 16), variant: "primary", data: { role: "copy-link" }, disabled: empty })}
      <button class="btn btn--ghost btn--md" type="button" data-role="create-short-link" aria-describedby="short-link-notice"${empty || shortUrl ? html` disabled` : ""}>${t(lang, "createShortLink")}</button>
      ${button({ label: saved ? t(lang, "buildSaved") : t(lang, "saveBuild"), icon: icon(saved ? "check" : "save", 16), data: { role: "save-build" }, disabled: empty || saved, className: saved ? "is-done" : "" })}
      ${button({ label: t(lang, "startNew"), icon: icon("plus", 16), data: { role: "start-new" }, disabled: empty })}
      <details class="export-menu">
        <summary class="btn btn--ghost" title="${t(lang, "exportTitle")}">${icon("file-text", 16)}<span>${t(lang, "exportTitle")}</span>${icon("chevron", 13)}</summary>
        <div class="export-menu__list">
          ${button({ label: t(lang, "copyMarkdown"), icon: icon("grid", 15), size: "sm", data: { role: "export-md" } })}
          ${button({ label: t(lang, "copyText"), icon: icon("file-text", 15), size: "sm", data: { role: "export-text" } })}
        </div>
      </details>
    </div>
    <p id="short-link-notice" class="fineprint build-share__status">${t(lang, "shortLinkNotice")}</p>
    <p class="fineprint build-share__status" data-role="short-status" role="status"></p>`;
}

async function copyText(text: string, btn: HTMLButtonElement, doneLabel: string): Promise<void> {
  const original = btn.innerHTML;
  const done = (): void => {
    btn.classList.add("is-done");
    btn.innerHTML = html`${icon("check", 15)}<span>${doneLabel}</span>`.value;
    window.setTimeout(() => {
      btn.classList.remove("is-done");
      btn.innerHTML = original;
    }, 1400);
  };
  try {
    await navigator.clipboard.writeText(text);
    done();
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    try {
      document.execCommand("copy");
      done();
    } catch {
      // Nothing more to try; the button simply does not flip to "copied".
    }
    area.remove();
  }
}

/** Wires copy/export buttons of a freshly rendered share card. */
export function bindShare(ctx: BuilderCtx): void {
  const root = ctx.container;
  const { lang } = ctx;
  const on = (role: string, run: (btn: HTMLButtonElement) => void): void => {
    const btn = root.querySelector<HTMLButtonElement>(`[data-role="${role}"]`);
    btn?.addEventListener("click", () => run(btn));
  };
  // The export menu is a <details>: close it on an outside click, Escape or after picking.
  const menu = root.querySelector<HTMLDetailsElement>(".export-menu");
  if (menu) {
    const close = (e: Event): void => {
      if (!menu.isConnected) {
        document.removeEventListener("click", close);
        return;
      }
      if (menu.open && !menu.contains(e.target as Node)) menu.open = false;
    };
    document.addEventListener("click", close);
    menu.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        menu.open = false;
        menu.querySelector("summary")?.focus();
      }
    });
    menu.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => window.setTimeout(() => (menu.open = false), 900)));
    // Where the button wraps to depends on the width: open toward the side with room.
    menu.addEventListener("toggle", () => {
      if (!menu.open) return;
      menu.classList.remove("is-flipped");
      const list = menu.querySelector<HTMLElement>(".export-menu__list");
      const r = list?.getBoundingClientRect();
      if (r && (r.left < 0 || r.right > document.documentElement.clientWidth)) menu.classList.add("is-flipped");
    });
  }
  const input = root.querySelector<HTMLInputElement>('[data-role="share-link"]');
  input?.addEventListener("click", () => input.select());
  on("copy-link", (btn) => void copyText(input?.value ?? "", btn, t(lang, "linkCopied")));
  on("create-short-link", (btn) => {
    const status = root.querySelector('[data-role="short-status"]');
    const build = canonicalizeListBuild(ctx.build, SLOT_ORDER);
    const key = JSON.stringify(build);
    btn.disabled = true;
    if (status) status.textContent = t(lang, "loading");
    void shortLinkFor(key, build).then(
      (url) => {
        if (!btn.isConnected || shareKey(ctx.build) !== key) return;
        if (input) input.value = url;
        if (status) status.textContent = t(lang, "shortLinkReady");
      },
      () => {
        if (!btn.isConnected || shareKey(ctx.build) !== key) return;
        btn.disabled = false;
        if (status) status.textContent = t(lang, "shortLinkFailed");
      }
    );
  });
  on("export-md", (btn) => void copyText(exportLines(ctx, "markdown"), btn, t(lang, "markupTableCopied")));
  on("export-text", (btn) => void copyText(exportLines(ctx, "text"), btn, t(lang, "markupTextCopied")));
  on("save-build", (btn) => {
    if (buildItemCount(ctx.build) === 0) return;
    saveBuild(ctx.build);
    btn.disabled = true;
    btn.classList.add("is-done");
    btn.innerHTML = html`${icon("check", 16)}<span>${t(lang, "buildSaved")}</span>`.value;
  });
}
