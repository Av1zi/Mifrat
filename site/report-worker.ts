/**
 * Visitor reports: a wrong or missing spec with a suggested fix, or a bug.
 *
 * - POST  /api/report         store one report (worker.ts)
 * - GET   /api/admin/reports  the newest reports, behind the admin password
 * - POST  /api/admin/reports  mark one handled, or open it again
 *
 * Each report is one row in the existing `ops_meta` key/value table,
 * `report:<ISO time>:<random>` = the report as JSON, so the primary key keeps
 * them in time order. Nothing about the sender is added to it. Reports never
 * change the catalog: the owner checks them first.
 */

import { isValidProductId } from "./src/lists";
import { REPORT_LIMITS, type ReportInput, type StoredReport } from "./src/report";
import type { StatsDb } from "./stats-worker";

/** Site-wide, so a flood from many addresses cannot fill the database. */
export const MAX_REPORTS_PER_DAY = 200;
/** Handled reports are deleted this long after they were marked. */
export const DONE_KEEP_DAYS = 90;
const REPORTS_SHOWN = 300;
const ID_RE = /^\d{4}-\d{2}-\d{2}T[\d:.]+Z:[0-9a-f]{8}$/;

/** "~" sorts after every character a report key can hold. */
const ADD =
  "INSERT INTO ops_meta (name, value) SELECT ?1, ?2 WHERE " +
  "(SELECT COUNT(*) FROM ops_meta WHERE name >= ?3 AND name < ?3 || '~') < ?4 RETURNING name";
const NEWEST =
  "SELECT name, value FROM ops_meta WHERE name >= 'report:' AND name < 'report:~' " +
  "ORDER BY json_extract(value, '$.done') IS NOT NULL, name DESC LIMIT ?";
const COUNT_OPEN =
  "SELECT COUNT(*) AS n FROM ops_meta WHERE name >= 'report:' AND name < 'report:~' " +
  "AND json_extract(value, '$.done') IS NULL";
const MARK_DONE = "UPDATE ops_meta SET value = json_set(value, '$.done', ?2) WHERE name = ?1 RETURNING name";
const REOPEN = "UPDATE ops_meta SET value = json_remove(value, '$.done') WHERE name = ?1 RETURNING name";
const PRUNE =
  "DELETE FROM ops_meta WHERE name >= 'report:' AND name < 'report:~' AND json_extract(value, '$.done') < ?";

/** Trimmed text within the field's limit; null when it is not text or too long. */
function text(input: unknown, limit: number): string | null {
  if (typeof input !== "string") return null;
  const value = input.trim();
  return value.length <= limit ? value : null;
}

export function parseReport(input: unknown): ReportInput | null {
  if (!input || typeof input !== "object" || Array.isArray(input)) return null;
  const raw = input as Record<string, unknown>;
  const note = text(raw.note, REPORT_LIMITS.note);
  if (note === null) return null;
  if (raw.kind === "bug") {
    const page = text(raw.page, REPORT_LIMITS.page);
    const device = text(raw.device, REPORT_LIMITS.device);
    return note !== "" && page !== null && device !== null ? { kind: "bug", note, page, device } : null;
  }
  if (raw.kind !== "spec") return null;
  const product = text(raw.product, REPORT_LIMITS.product);
  const category = text(raw.category, REPORT_LIMITS.category);
  const field = text(raw.field, REPORT_LIMITS.field);
  const shown = text(raw.shown, REPORT_LIMITS.shown);
  const fix = text(raw.fix, REPORT_LIMITS.fix);
  const source = text(raw.source, REPORT_LIMITS.source);
  if (product === null || !isValidProductId(product)) return null;
  if (category === null || !/^[a-z_]+$/.test(category)) return null;
  if (field === null || !/^[a-z0-9_]+$/.test(field)) return null;
  if (shown === null || fix === null || source === null) return null;
  // "Something is wrong" without saying what gives nobody anything to act on.
  if (fix === "" && note === "") return null;
  return { kind: "spec", product, category, field, shown, fix, source, note };
}

/** False when the day's site-wide limit is reached. */
export async function saveReport(db: StatsDb, report: ReportInput, now: Date): Promise<boolean> {
  const at = now.toISOString();
  const random = [...crypto.getRandomValues(new Uint8Array(4))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const row = await db
    .prepare(ADD)
    .bind(`report:${at}:${random}`, JSON.stringify(report), `report:${at.slice(0, 10)}`, MAX_REPORTS_PER_DAY)
    .first<{ name: string }>();
  return row !== null;
}

/** Open reports first, newest first in each group. */
export async function listReports(db: StatsDb): Promise<StoredReport[]> {
  const { results } = await db.prepare(NEWEST).bind(REPORTS_SHOWN).all<{ name: string; value: string }>();
  return results.map(({ name, value }) => {
    const id = name.slice("report:".length);
    return { ...(JSON.parse(value) as ReportInput), id, at: id.slice(0, id.lastIndexOf(":")) };
  });
}

export async function openReports(db: StatsDb): Promise<number> {
  return (await db.prepare(COUNT_OPEN).first<{ n: number }>())?.n ?? 0;
}

/** `{id, done}` from the admin console. Returns the HTTP status to answer with. */
export async function markReport(db: StatsDb, input: unknown, now: Date): Promise<200 | 400 | 404> {
  if (!input || typeof input !== "object") return 400;
  const { id, done } = input as Record<string, unknown>;
  if (typeof id !== "string" || !ID_RE.test(id) || typeof done !== "boolean") return 400;
  const query = done ? db.prepare(MARK_DONE).bind(`report:${id}`, now.toISOString()) : db.prepare(REOPEN).bind(`report:${id}`);
  return (await query.first<{ name: string }>()) ? 200 : 404;
}

export async function pruneReports(db: StatsDb, now: Date): Promise<void> {
  await db.prepare(PRUNE).bind(new Date(now.getTime() - DONE_KEEP_DAYS * 86_400_000).toISOString()).run();
}
