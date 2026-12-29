/**
 * Site statistics: aggregate counts only, no visitor identifiers.
 *
 * - POST /api/visit    adds one to today's visitor count. The browser remembers
 *                      the last day it was counted (src/visit.ts), so nothing
 *                      that identifies it is sent or stored.
 * - GET  /api/popular  how many shared builds use each part.
 *
 * Counts live in the existing `ops_meta` key/value table, so no migration is
 * needed: `visitors:day:2026-12-30`, `visitors:month:2026-12`, `visitors:all`.
 */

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

const ADD_ONE =
  "INSERT INTO ops_meta (name, value) VALUES (?, '1') " +
  "ON CONFLICT(name) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)";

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
  const names = [`visitors:day:${date}`];
  if (visit.month) names.push(`visitors:month:${date.slice(0, 7)}`);
  if (visit.first) names.push("visitors:all");
  for (const name of names) await db.prepare(ADD_ONE).bind(name).run();
}

export async function visitorStats(db: StatsDb): Promise<VisitorStats> {
  const list = async (kind: string, limit: number) => {
    const prefix = `visitors:${kind}:`;
    const { results } = await db
      .prepare("SELECT name, value FROM ops_meta WHERE name LIKE ? ORDER BY name DESC LIMIT ?")
      .bind(`${prefix}%`, limit)
      .all<{ name: string; value: string }>();
    return results.map((r) => ({ period: r.name.slice(prefix.length), visitors: Number(r.value) }));
  };
  const all = await db
    .prepare("SELECT value FROM ops_meta WHERE name = 'visitors:all'")
    .first<{ value: string }>();
  return {
    days: await list("day", HISTORY_DAYS),
    months: await list("month", 24),
    all: Number(all?.value ?? 0),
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
