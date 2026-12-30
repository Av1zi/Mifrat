/**
 * Anonymous activity reports (activity-worker.ts). While the page is visible
 * the browser reports at most once per 5 minutes that the site is open, with
 * the ids of parts and build links viewed since the last report. No visitor
 * id is sent. What was already counted today is remembered in this browser
 * only, so each part or link counts once per browser per day.
 */

import { israelDay, optedOut } from "./visit";

export const ACTIVITY_KEY = "mifrat:activity";
export const LIVE_WINDOW_MS = 5 * 60_000;
export const MAX_VIEWS_PER_REPORT = 10;
/** Past this many in a day the oldest are forgotten, to bound storage. */
const MAX_REMEMBERED = 300;
/** The first report waits this long, so it can carry the page's own part. */
const FIRST_REPORT_MS = 5000;
const CHECK_MS = 30_000;

export interface ActivityReport {
  /** First report of this browser in the current 5 minutes. */
  live: boolean;
  /** First report of this browser this week. */
  week: boolean;
  parts: string[];
  builds: string[];
}

export interface HotItems {
  parts: Array<{ id: string; views: number }>;
  builds: Array<{ id: string; views: number; build: Record<string, string[]> }>;
}

export interface ActivityStats {
  now: number;
  /** 5-minute windows of the last 24 hours, oldest first; empty ones are left out. */
  live: Array<{ at: string; browsers: number }>;
  /** Newest first; `period` is the Sunday. */
  weeks: Array<{ period: string; visitors: number }>;
  /** Today passed the daily limit, so its later views were not counted. */
  capped: boolean;
  /** Last 7 and last 30 days. */
  week: HotItems;
  month: HotItems;
}

/** The Sunday (YYYY-MM-DD) that starts the week of a calendar date. */
export function weekStart(date: string): string {
  const at = new Date(`${date}T00:00:00Z`);
  at.setUTCDate(at.getUTCDate() - at.getUTCDay());
  return at.toISOString().slice(0, 10);
}

type Kind = "p" | "b";

interface Remembered {
  day: string;
  window: number;
  seen: string[];
}

function parse(raw: string | null): Remembered {
  try {
    const { day, window, seen } = JSON.parse(raw ?? "") as Remembered;
    if (typeof day === "string" && typeof window === "number" && Array.isArray(seen)) return { day, window, seen };
  } catch {
    // Missing or corrupt: start again.
  }
  return { day: "", window: -1, seen: [] };
}

interface TrackerEnv {
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  fetch: typeof fetch;
  now: () => Date;
}

export function createTracker({ storage, fetch, now }: TrackerEnv) {
  const pending: string[] = [];
  return {
    view(kind: Kind, id: string): void {
      const key = `${kind}:${id}`;
      try {
        const last = parse(storage.getItem(ACTIVITY_KEY));
        const seen = last.day === israelDay(now()) && last.seen.includes(key);
        if (!seen && !pending.includes(key)) pending.push(key);
      } catch {
        // Counting never affects the page.
      }
    },
    /** `leaving`: also send views that would otherwise wait for the next window. */
    async report(leaving: boolean): Promise<void> {
      try {
        const at = now();
        const day = israelDay(at);
        const window = Math.floor(at.getTime() / LIVE_WINDOW_MS);
        const before = storage.getItem(ACTIVITY_KEY);
        const last = parse(before);
        const live = last.window !== window;
        if (!live && !(leaving && pending.length > 0)) return;
        const batch = pending.slice(0, MAX_VIEWS_PER_REPORT);
        const seen = last.day === day ? last.seen : [];
        const after = JSON.stringify({ day, window, seen: [...seen, ...batch].slice(-MAX_REMEMBERED) });
        // Write before sending: a browser that cannot remember being counted
        // would otherwise count again on every page load.
        storage.setItem(ACTIVITY_KEY, after);
        pending.splice(0, batch.length);
        const of = (kind: Kind) => batch.filter((k) => k.startsWith(`${kind}:`)).map((k) => k.slice(2));
        const report: ActivityReport = { live, week: last.day < weekStart(day), parts: of("p"), builds: of("b") };
        const sent = await fetch("/api/activity", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(report),
          keepalive: true,
        }).then((res) => res.ok, () => false);
        if (sent) return;
        // Not counted: forget it, so a later report tries again.
        pending.unshift(...batch);
        if (storage.getItem(ACTIVITY_KEY) !== after) return;
        if (before === null) storage.removeItem(ACTIVITY_KEY);
        else storage.setItem(ACTIVITY_KEY, before);
      } catch {
        // Counting never affects the page.
      }
    },
  };
}

let tracker: ReturnType<typeof createTracker> | null = null;

export function notePartView(id: string): void {
  tracker?.view("p", id);
}

export function noteBuildView(id: string): void {
  tracker?.view("b", id);
}

export function startActivity(): void {
  if (optedOut()) return;
  try {
    tracker = createTracker({ storage: localStorage, fetch: fetch.bind(globalThis), now: () => new Date() });
  } catch {
    // Reading localStorage throws when site data is blocked: not counted.
    return;
  }
  const active = tracker;
  const check = (): void => {
    if (document.visibilityState === "visible") void active.report(false);
  };
  window.setTimeout(check, FIRST_REPORT_MS);
  window.setInterval(check, CHECK_MS);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") void active.report(true);
  });
}
