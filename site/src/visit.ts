/**
 * Anonymous visitor count. The browser keeps one date, the last day it was
 * counted, and sends only whether this is its first visit of the month and
 * its first ever. No id, page address, referrer or device details are sent.
 * Activity while the site is open is counted separately (activity.ts).
 */

import { readItem } from "./storage";

export const VISIT_KEY = "mifrat:visit";

interface VisitEnv {
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  fetch: typeof fetch;
  /** Do Not Track or Global Privacy Control is on, or the browser is automated. */
  skip: boolean;
  now: Date;
}

export function israelDay(at: Date): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Jerusalem",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(at);
}

export async function countVisit({ storage, fetch, skip, now }: VisitEnv): Promise<void> {
  if (skip) return;
  try {
    const today = israelDay(now);
    const last = storage.getItem(VISIT_KEY);
    if (last === today) return;
    // Write before sending: a browser that cannot remember being counted
    // (blocked storage) would otherwise count again on every page load.
    storage.setItem(VISIT_KEY, today);
    const sent = await fetch("/api/visit", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        month: last?.slice(0, 7) !== today.slice(0, 7),
        first: last === null,
      }),
      keepalive: true,
    }).then((res) => res.ok, () => false);
    // Not counted: put the old value back so the next page load tries again.
    if (!sent) {
      if (last === null) storage.removeItem(VISIT_KEY);
      else storage.setItem(VISIT_KEY, last);
    }
  } catch {
    // Counting never affects the page.
  }
}

/** Set from the admin console's Metrics tab, to leave the owner's browser out. */
export const IGNORE_KEY = "mifrat:not-counted";
/** Claude's desktop browser pane, headless browsers, and search engines that run the page. */
const TEST_BROWSER_RE = /\bClaude\b|Electron\/|Headless|(?:google|bing|yandex|apple|duckduck|petal)bot|Google-InspectionTool|GoogleOther/i;

export function isTestBrowser(userAgent: string): boolean {
  return TEST_BROWSER_RE.test(userAgent);
}

/** Tracking signals, automated browsers, and browsers the owner left out. */
export function optedOut(): boolean {
  const nav = navigator as Navigator & { globalPrivacyControl?: boolean };
  return (
    nav.globalPrivacyControl === true ||
    nav.doNotTrack === "1" ||
    nav.webdriver === true ||
    isTestBrowser(nav.userAgent) ||
    readItem(IGNORE_KEY) === "1"
  );
}

export function countThisVisit(): void {
  const skip = optedOut();
  try {
    void countVisit({ storage: localStorage, fetch: fetch.bind(globalThis), skip, now: new Date() });
  } catch {
    // Reading localStorage throws when site data is blocked: not counted.
  }
}
