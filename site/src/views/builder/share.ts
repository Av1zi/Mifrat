import { BUILD_SLOTS } from "../../build";
import { t } from "../../i18n";
import { icon } from "../../icons";
import { canonicalizeListBuild, createListLink, LinkLimitError, listUrl } from "../../lists";
import { isBuildSaved, saveBuild } from "../../savedBuilds";
import { appUrl, buildHash, buildItemCount, type BuildMap } from "../../state";
import type { Lang } from "../../types";
import { button } from "../../ui/button";
import { html, type Html } from "../../ui/html";
import { exportLines, type BuilderCtx } from "./parts";

const SLOT_ORDER = BUILD_SLOTS.map((slot) => slot.id);

/** Short links already known this session, by share key: an unchanged build is never POSTed again. */
const knownLinks = new Map<string, string>();

/** Explicit requests for the same build share one pending POST. */
const inflight = new Map<string, Promise<string>>();

/** The Worker's dedup key: slot order and id order do not change the link. */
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

/** A longer wait than this (a daily limit) shows the full link instead of an animation. */
const MAX_WAIT_MS = 2 * 60_000;
const MAX_RETRIES = 5;
const DOTS_MS = 400;
/** While the server asks for a pause, no build on this page sends another request. */
let limitedUntil = 0;

function fullLink(build: BuildMap): string {
  return `${appUrl()}${buildHash(build)}`;
}

/** The box's button: it offers to create the link until the build has one, then to copy it. */
function linkLabel(lang: Lang, hasLink: boolean): Html {
  return hasLink ? html`${icon("copy", 16)}<span>${t(lang, "copyLink")}</span>` : html`${icon("link", 16)}<span>${t(lang, "createLink")}</span>`;
}

/**
 * The short link is stored only when the visitor asks for it: with the box's
 * button, or by exporting the build. Until then the box says how to get one.
 */
export function shareCard(ctx: BuilderCtx): Html {
  const { lang, build } = ctx;
  const empty = buildItemCount(build) === 0;
  const shortUrl = empty ? "" : knownLinks.get(shareKey(build)) ?? "";
  const saved = !empty && isBuildSaved(build);
  // The link is Latin text: its row reads left to right in both languages.
  return html`<div class="build-share">
      <div class="build-share__link" dir="ltr">
        ${icon("link", 16)}
        <input data-role="share-link" type="text" readonly value="${shortUrl}" placeholder="${t(lang, empty ? "shareLinkEmpty" : "shareLinkIdle")}" aria-label="${t(lang, "shareLinkAria")}" aria-describedby="share-note">
        <button type="button" class="btn btn--primary btn--md" data-role="copy-link"${empty ? html` disabled` : ""}>${linkLabel(lang, shortUrl !== "")}</button>
      </div>
      <div class="build-share__actions">
        ${button({ label: saved ? t(lang, "buildSaved") : t(lang, "saveBuild"), icon: icon(saved ? "check" : "save", 16), data: { role: "save-build" }, disabled: empty || saved, className: saved ? "is-done" : "" })}
        <details class="export-menu">
          <summary class="btn btn--ghost btn--md">${icon("file-text", 16)}<span>${t(lang, "exportTitle")}</span>${icon("chevron", 13)}</summary>
          <div class="export-menu__list">
            ${button({ label: t(lang, "copyMarkdown"), icon: icon("grid", 15), size: "sm", data: { role: "export-md" } })}
            ${button({ label: t(lang, "copyText"), icon: icon("file-text", 15), size: "sm", data: { role: "export-text" } })}
          </div>
        </details>
        ${button({ label: t(lang, "startNew"), icon: icon("plus", 16), data: { role: "start-new" }, disabled: empty })}
      </div>
      <p id="share-note" class="fineprint build-share__note" data-role="share-note" role="status">${t(lang, "shortLinkNotice")}</p>
    </div>`;
}

function copyWithTextarea(text: string): boolean {
  const area = document.createElement("textarea");
  area.value = text;
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    // Nothing more to try; the button simply does not flip to "copied".
  }
  area.remove();
  return ok;
}

async function writeClipboard(text: string | Promise<string>): Promise<boolean> {
  try {
    if (typeof text !== "string" && typeof ClipboardItem !== "undefined") {
      // Safari only allows a copy inside the click itself, so the link that is
      // still being created goes in as a promise.
      const blob = text.then((value) => new Blob([value], { type: "text/plain" }));
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
    } else {
      await navigator.clipboard.writeText(await text);
    }
    return true;
  } catch {
    const value = await text;
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      return copyWithTextarea(value);
    }
  }
}

async function copyText(text: string | Promise<string>, btn: HTMLButtonElement, doneLabel: string): Promise<void> {
  if (btn.classList.contains("is-done")) return;
  btn.disabled = true;
  const copied = await writeClipboard(text);
  btn.disabled = false;
  if (!copied) return;
  // Read after the wait: making the link turns "Create link" into "Copy link".
  const original = btn.innerHTML;
  btn.classList.add("is-done");
  btn.innerHTML = html`${icon("check", 15)}<span>${doneLabel}</span>`.value;
  window.setTimeout(() => {
    btn.classList.remove("is-done");
    btn.innerHTML = original;
  }, 1400);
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
  const key = shareKey(ctx.build);
  const current = (): boolean => !!input?.isConnected && shareKey(ctx.build) === key;
  const note = (text: string): void => {
    const el = root.querySelector('[data-role="share-note"]');
    if (el) el.textContent = text;
  };
  const offerCopy = (): void => {
    const btn = root.querySelector<HTMLButtonElement>('[data-role="copy-link"]');
    if (btn && !btn.classList.contains("is-done")) btn.innerHTML = linkLabel(lang, true).value;
  };
  let dots = 0;
  let retries = 0;
  const stopWaiting = (): void => {
    if (!dots || !input) return;
    window.clearInterval(dots);
    dots = 0;
    input.dir = "ltr";
    input.placeholder = t(lang, "shareLinkPending");
    if (input.parentElement) input.parentElement.title = "";
  };
  /** "Loading", "Loading." ... "Loading....", until the server takes requests again. */
  const wait = (): void => {
    if (dots || !input || !current()) return;
    const label = t(lang, "shareLinkLoading");
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    let step = 0;
    const draw = (): void => {
      if (!current()) return stopWaiting();
      input.placeholder = label + ".".repeat(still ? 3 : step++ % 5);
    };
    input.dir = lang === "he" ? "rtl" : "ltr";
    if (input.parentElement) input.parentElement.title = t(lang, "shareLinkWaiting");
    note(t(lang, "shareLinkWaiting"));
    offerCopy();
    draw();
    dots = window.setInterval(draw, DOTS_MS);
    const retry = (): void => {
      if (!current()) return;
      const left = limitedUntil - Date.now();
      if (left > 0) return void window.setTimeout(retry, left);
      retries++;
      void link();
    };
    retry();
  };
  /** The short link, or the full one when the server cannot make it. Never rejects. */
  const link = (): Promise<string> => {
    const build = canonicalizeListBuild(ctx.build, SLOT_ORDER);
    const full = fullLink(ctx.build);
    const show = (url: string, failed: boolean): string => {
      if (!input || !current()) return url;
      stopWaiting();
      input.value = url;
      offerCopy();
      note(t(lang, failed ? "shortLinkFailed" : "shortLinkNotice"));
      return url;
    };
    if (!knownLinks.has(key) && Date.now() < limitedUntil) {
      wait();
      return Promise.resolve(full);
    }
    if (input) input.placeholder = t(lang, "shareLinkPending");
    return shortLinkFor(key, build).then(
      (url) => show(url, false),
      (err: unknown) => {
        if (!(err instanceof LinkLimitError) || err.retryMs > MAX_WAIT_MS || retries >= MAX_RETRIES) return show(full, true);
        limitedUntil = Date.now() + err.retryMs;
        stopWaiting();
        wait();
        return full;
      }
    );
  };
  input?.addEventListener("click", () => input.select());
  on("copy-link", (btn) => {
    if (buildItemCount(ctx.build) === 0) return;
    void copyText(knownLinks.get(key) ?? link(), btn, t(lang, "linkCopied"));
  });
  /** The parts list with the build's link under it, so a pasted build leads back here. */
  const exported = (mode: "markdown" | "text"): string | Promise<string> => {
    if (buildItemCount(ctx.build) === 0) return exportLines(ctx, mode);
    const known = knownLinks.get(key);
    return known ? exportLines(ctx, mode, known) : link().then((url) => exportLines(ctx, mode, url));
  };
  on("export-md", (btn) => void copyText(exported("markdown"), btn, t(lang, "markupTableCopied")));
  on("export-text", (btn) => void copyText(exported("text"), btn, t(lang, "markupTextCopied")));
  on("save-build", (btn) => {
    if (buildItemCount(ctx.build) === 0) return;
    if (!saveBuild(ctx.build)) {
      note(t(lang, "buildSaveFailed"));
      return;
    }
    btn.disabled = true;
    btn.classList.add("is-done");
    btn.innerHTML = html`${icon("check", 16)}<span>${t(lang, "buildSaved")}</span>`.value;
  });
}
