/**
 * Anonymous activity counts for the Metrics tab: how many browsers have the
 * site open, which parts are viewed and which build links are opened.
 *
 * - POST /api/activity        one batched report from a visible page (src/activity.ts)
 * - GET  /api/admin/activity  the totals, behind the admin password (ops-worker.ts)
 *
 * Only totals are stored, in the existing `ops_meta` key/value table:
 *   live:<UTC 5-minute window>       browsers that reported in it (kept 2 days)
 *   week:<Sunday>                    browsers seen that Israel week
 *   views:<Israel date>:p:<part id>  browsers that viewed the part that day
 *   views:<Israel date>:b:<list id>  browsers that opened the build link that day
 *   views:<Israel date>:t:           all of the day's views (kept 90 days, like p and b)
 */

import {
  LIVE_WINDOW_MS,
  MAX_VIEWS_PER_REPORT,
  weekStart,
  type ActivityReport,
  type ActivityStats,
  type HotItems,
} from "./src/activity";
import { isValidListId, isValidProductId } from "./src/lists";
import { israelParts } from "./src/ops/rules";
import type { StatsDb } from "./stats-worker";

const DAY_MS = 86_400_000;
const LIVE_KEEP_MS = 2 * DAY_MS;
const VIEWS_KEEP_DAYS = 90;
const WEEKS_SHOWN = 26;
/** Wider than the console shows, so retired ids can still be folded together. */
const HOT_PARTS = 60;
const HOT_BUILDS = 15;
/** Leaves most of D1's free 100,000 daily row writes for build links. */
export const MAX_VIEWS_PER_DAY = 10_000;

const ADD =
  "INSERT INTO ops_meta (name, value) VALUES (?1, CAST(?2 AS TEXT)) " +
  "ON CONFLICT(name) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + ?2 AS TEXT)";
const ADD_BUILD =
  "INSERT INTO ops_meta (name, value) SELECT ?1, '1' WHERE EXISTS (SELECT 1 FROM lists WHERE id = ?2) " +
  "ON CONFLICT(name) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)";

function ids(input: unknown, valid: (id: string) => boolean): string[] | null {
  if (!Array.isArray(input) || input.length > MAX_VIEWS_PER_REPORT) return null;
  if (!input.every((id): id is string => typeof id === "string" && valid(id))) return null;
  return [...new Set(input)];
}

export function parseActivity(input: unknown): ActivityReport | null {
  if (!input || typeof input !== "object" || Array.isArray(input)) return null;
  const { live, week, parts, builds } = input as Record<string, unknown>;
  if (typeof live !== "boolean" || typeof week !== "boolean") return null;
  const partIds = ids(parts, isValidProductId);
  const buildIds = ids(builds, isValidListId);
  return partIds && buildIds ? { live, week, parts: partIds, builds: buildIds } : null;
}

/** "live:2026-12-30T18:05": the 5-minute window an instant falls in. */
function liveName(ms: number): string {
  return `live:${new Date(Math.floor(ms / LIVE_WINDOW_MS) * LIVE_WINDOW_MS).toISOString().slice(0, 16)}`;
}

export async function countActivity(db: StatsDb, report: ActivityReport, now: Date): Promise<void> {
  const { date } = israelParts(now);
  if (report.live) await db.prepare(ADD).bind(liveName(now.getTime()), 1).run();
  if (report.week) await db.prepare(ADD).bind(`week:${weekStart(date)}`, 1).run();
  const views = report.parts.length + report.builds.length;
  if (views === 0) return;
  // Past the day's limit the total is not written either, so no row comes back.
  const total = await db
    .prepare(`${ADD} WHERE CAST(value AS INTEGER) <= ?3 RETURNING value`)
    .bind(`views:${date}:t:`, views, MAX_VIEWS_PER_DAY)
    .first<{ value: string }>();
  if (!total || Number(total.value) > MAX_VIEWS_PER_DAY) return;
  for (const id of report.parts) await db.prepare(ADD).bind(`views:${date}:p:${id}`, 1).run();
  for (const id of report.builds) await db.prepare(ADD_BUILD).bind(`views:${date}:b:${id}`, id).run();
}

async function liveCounts(db: StatsDb, now: Date): Promise<Pick<ActivityStats, "now" | "live">> {
  const { results } = await db
    .prepare("SELECT name, value FROM ops_meta WHERE name >= ? AND name < 'live:~' ORDER BY name")
    .bind(liveName(now.getTime() - DAY_MS))
    .all<{ name: string; value: string }>();
  const live = results.map((r) => ({ at: `${r.name.slice(5)}:00.000Z`, browsers: Number(r.value) }));
  // The current window is still filling, so the one before it counts too.
  const recent = new Set([liveName(now.getTime()), liveName(now.getTime() - LIVE_WINDOW_MS)]);
  const browsers = results.filter((r) => recent.has(r.name)).map((r) => Number(r.value));
  return { now: Math.max(0, ...browsers), live };
}

// `views:2026-12-30:p:<id>`: the kind is character 18, the id starts at 20.
const HOT_SQL =
  "SELECT substr(name, 20) AS id, SUM(CAST(value AS INTEGER)) AS views FROM ops_meta " +
  "WHERE name >= ? AND name < 'views:~' AND substr(name, 18, 1) = ? " +
  "GROUP BY substr(name, 20) ORDER BY views DESC, id LIMIT ?";

async function hot(db: StatsDb, days: number, now: Date): Promise<HotItems> {
  const since = `views:${israelParts(new Date(now.getTime() - (days - 1) * DAY_MS)).date}:`;
  const parts = await db.prepare(HOT_SQL).bind(since, "p", HOT_PARTS).all<{ id: string; views: number }>();
  const builds = await db
    .prepare(
      `SELECT v.id AS id, v.views AS views, lists.build AS build FROM (${HOT_SQL}) AS v ` +
        "JOIN lists ON lists.id = v.id ORDER BY v.views DESC, v.id"
    )
    .bind(since, "b", HOT_BUILDS)
    .all<{ id: string; views: number; build: string }>();
  return {
    parts: parts.results,
    builds: builds.results.map((r) => ({ ...r, build: JSON.parse(r.build) as Record<string, string[]> })),
  };
}

export async function activityStats(db: StatsDb, now: Date): Promise<ActivityStats> {
  const weeks = await db
    .prepare("SELECT name, value FROM ops_meta WHERE name >= 'week:' AND name < 'week:~' ORDER BY name DESC LIMIT ?")
    .bind(WEEKS_SHOWN)
    .all<{ name: string; value: string }>();
  const total = await db
    .prepare("SELECT value FROM ops_meta WHERE name = ?")
    .bind(`views:${israelParts(now).date}:t:`)
    .first<{ value: string }>();
  return {
    ...(await liveCounts(db, now)),
    weeks: weeks.results.map((r) => ({ period: r.name.slice(5), visitors: Number(r.value) })),
    capped: Number(total?.value ?? 0) > MAX_VIEWS_PER_DAY,
    week: await hot(db, 7, now),
    month: await hot(db, 30, now),
  };
}

/** The console refreshes this one number every minute. */
export async function liveNow(db: StatsDb, now: Date): Promise<number> {
  return (await liveCounts(db, now)).now;
}

/** Cron: drop live windows after 2 days and view counts after 90. */
export async function pruneActivity(db: StatsDb, now: Date): Promise<void> {
  const viewsCutoff = israelParts(new Date(now.getTime() - VIEWS_KEEP_DAYS * DAY_MS)).date;
  const remove = "DELETE FROM ops_meta WHERE name >= ? AND name < ?";
  await db.prepare(remove).bind("live:", liveName(now.getTime() - LIVE_KEEP_MS)).run();
  await db.prepare(remove).bind("views:", `views:${viewsCutoff}`).run();
}
