/**
 * Site statistics: aggregate counts only, no visitor identifiers.
 *
 * - POST /api/visit    adds one to today's visitor count. The browser remembers
 *                      the last day it was counted (src/visit.ts), so nothing
 *                      that identifies it is sent or stored.
 * - GET  /api/popular  how many shared builds use each part.
 *
 * Counts live in the existing `ops_meta` key/value table, one row per day:
 * `visitors:2026-12-30` = {"day":9,"month":4,"first":2}, where `month` and
 * `first` are the visitors new that month and new ever. Month and all-time
 * totals are sums of those, so a visit costs one row write (D1's free plan
 * allows 100,000 a day). Rows from before 2026-12-31 (`visitors:day:<day>`,
 * `visitors:month:<month>`, `visitors:all`) are added in when reading.
 */

import { weekStart } from "./src/activity";
import { BUILD_SLOTS } from "./src/build";
import { israelParts } from "./src/ops/rules";
import type { PopularData, VisitorStats } from "./src/popular";

interface D1PreparedStatement {
  bind(...values: unknown[]): D1PreparedStatement;
  first<T>(): Promise<T | null>;
  run(): Promise<unknown>;
  all<T>(): Promise<{ results: T[] }>;
}

export interface StatsDb {
  prepare(query: string): D1PreparedStatement;
}

/**
 * Builds saved before the privacy policy described this use are not counted
 * (that also leaves out pre-launch test links).
 */
export const POPULAR_SINCE = "2026-12-30T00:00:00.000Z";
/** A part in a single build says something about that build, not about popularity. */
export const MIN_BUILDS_PER_PART = 2;
const MAX_PARTS_PER_SLOT = 40;
const HISTORY_DAYS = 90;

const HISTORY_MONTHS = 24;

const ADD_VISIT =
  "INSERT INTO ops_meta (name, value) VALUES " +
  "(?1, json_object('day', 1, 'month', CAST(?2 AS INTEGER), 'first', CAST(?3 AS INTEGER))) " +
  "ON CONFLICT(name) DO UPDATE SET value = json_object(" +
  "'day', json_extract(value, '$.day') + 1, " +
  "'month', json_extract(value, '$.month') + CAST(?2 AS INTEGER), " +
  "'first', json_extract(value, '$.first') + CAST(?3 AS INTEGER))";

/** `{month, first}`: is this the browser's first visit this month / ever. */
export function parseVisit(input: unknown): { month: boolean; first: boolean } | null {
  if (!input || typeof input !== "object" || Array.isArray(input)) return null;
  const { month, first } = input as Record<string, unknown>;
  return typeof month === "boolean" && typeof first === "boolean" ? { month, first } : null;
}

export async function countVisit(
  db: StatsDb,
  visit: { month: boolean; first: boolean },
  now: Date
): Promise<void> {
  const { date } = israelParts(now);
  await db
    .prepare(ADD_VISIT)
    .bind(`visitors:${date}`, visit.month ? 1 : 0, visit.first ? 1 : 0)
    .run();
}

export async function visitorStats(db: StatsDb): Promise<VisitorStats> {
  const { results } = await db
    .prepare("SELECT name, value FROM ops_meta WHERE name LIKE 'visitors:%' ORDER BY name")
    .all<{ name: string; value: string }>();
  const days = new Map<string, number>();
  const fresh = new Map<string, number>();
  const months = new Map<string, number>();
  let all = 0;
  const add = (totals: Map<string, number>, period: string, n: number): void =>
    void totals.set(period, (totals.get(period) ?? 0) + n);
  const oldDays: Array<[string, number]> = [];
  let oldAll = 0;
  for (const { name, value } of results) {
    const [, kind, period] = name.split(":");
    if (kind === "all") oldAll = Number(value);
    else if (kind === "day") oldDays.push([period, Number(value)]);
    else if (kind === "month") add(months, period, Number(value));
    else {
      const count = JSON.parse(value) as { day: number; month: number; first: number };
      add(days, kind, count.day);
      add(fresh, kind, count.first);
      if (count.month > 0) add(months, kind.slice(0, 7), count.month);
      all += count.first;
    }
  }
  // The old rows kept no new visitors per day, but they cover only the first
  // two days: everyone was new on the first, so the rest were new on the second.
  all += oldAll;
  for (const [day, visitors] of oldDays) {
    const isNew = Math.min(visitors, oldAll);
    oldAll -= isNew;
    add(days, day, visitors);
    add(fresh, day, isNew);
  }
  const newest = (totals: Map<string, number>, limit: number) =>
    [...totals]
      .map(([period, visitors]) => ({ period, visitors }))
      .sort((a, b) => b.period.localeCompare(a.period))
      .slice(0, limit);
  const firstDay = [...days.keys()].sort()[0];
  const began = firstDay === undefined ? null : weekStart(firstDay);
  const inFirstWeek = [...fresh].filter(([day]) => weekStart(day) === began);
  return {
    days: newest(days, HISTORY_DAYS).map((d) => ({ ...d, fresh: fresh.get(d.period) ?? 0 })),
    months: newest(months, HISTORY_MONTHS),
    all,
    firstWeek: began === null ? null : { period: began, visitors: inFirstWeek.reduce((sum, [, n]) => sum + n, 0) },
  };
}

const SLOTS = BUILD_SLOTS.map((s) => s.id).filter((id) => id !== "extras");

// One row per part per slot. A build counts once per part, so two identical
// memory kits in one build are still one build.
const PARTS_SQL =
  "SELECT slot.key AS slot, part.value AS id, COUNT(DISTINCT lists.id) AS builds " +
  "FROM lists, json_each(lists.build) AS slot, json_each(slot.value) AS part " +
  "WHERE lists.created_at >= ? GROUP BY slot.key, part.value " +
  "HAVING COUNT(DISTINCT lists.id) >= ? ORDER BY builds DESC, id";
const SLOTS_SQL =
  "SELECT slot.key AS slot, COUNT(*) AS builds " +
  "FROM lists, json_each(lists.build) AS slot WHERE lists.created_at >= ? GROUP BY slot.key";

export async function popularParts(db: StatsDb): Promise<PopularData> {
  const totals = await db
    .prepare(SLOTS_SQL)
    .bind(POPULAR_SINCE)
    .all<{ slot: string; builds: number }>();
  const parts = await db
    .prepare(PARTS_SQL)
    .bind(POPULAR_SINCE, MIN_BUILDS_PER_PART)
    .all<{ slot: string; id: string; builds: number }>();
  const out: PopularData = { slots: {} };
  for (const slot of SLOTS) {
    out.slots[slot] = {
      builds: totals.results.find((r) => r.slot === slot)?.builds ?? 0,
      parts: parts.results
        .filter((r) => r.slot === slot)
        .slice(0, MAX_PARTS_PER_SLOT)
        .map(({ id, builds }) => ({ id, builds })),
    };
  }
  return out;
}
