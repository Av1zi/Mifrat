// Data access for the admin console. The ops files are static assets under
// /admin/data/ (copied by scripts/copy-data.mjs); the Worker serves them,
// and the page, only after the ADMIN_PASSWORD check. Runs and alerts come
// from the Worker's admin API (same password; the browser resends it).

import type { OpsChanges, OpsChecks, OpsStatus } from "../ops/types";
import { CHECKS_SCHEMA, OPS_SCHEMA } from "../ops/types";
import { HIDDEN_CATEGORY } from "../i18n";
import type { ActivityStats } from "../activity";
import type { VisitorStats } from "../popular";
import type { StoredReport } from "../report";
import type { Product } from "../types";

export interface RunRow {
  vendor: string;
  at: string;
  ok: number;
  outcome: string;
  detail: string | null;
  items: number | null;
}

export interface AlertRow {
  key: string;
  severity: string;
  title: string;
  detail: string;
  opened_at: string;
  last_push: string | null;
  closed_at: string | null;
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(path, { cache: "no-store", credentials: "same-origin" });
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
  return (await res.json()) as T;
}

export async function loadStatus(): Promise<OpsStatus> {
  const status = await getJson<OpsStatus>("/admin/data/status.json");
  if (status.schema !== OPS_SCHEMA) throw new Error(`status.json schema ${status.schema}, expected ${OPS_SCHEMA}`);
  return status;
}

export async function loadChanges(): Promise<OpsChanges> {
  const changes = await getJson<OpsChanges>("/admin/data/changes.json");
  if (changes.schema !== OPS_SCHEMA) throw new Error(`changes.json schema ${changes.schema}, expected ${OPS_SCHEMA}`);
  if (!Array.isArray(changes.events) || !Array.isArray(changes.absent)) throw new Error("changes.json is missing event history");
  return changes;
}

/** The last publish's check results; null before the first run_checks.py publish. */
export async function loadChecks(): Promise<OpsChecks | null> {
  try {
    const checks = await getJson<OpsChecks>("/admin/data/checks.json");
    return checks.schema === CHECKS_SCHEMA && Array.isArray(checks.checks) ? checks : null;
  } catch {
    return null;
  }
}

/** Products in the review bucket the public site hides; null when unavailable. */
export async function loadHidden(): Promise<Product[] | null> {
  try {
    const products = await getJson<Product[]>(`/data/site/${HIDDEN_CATEGORY}.json`);
    return Array.isArray(products) ? products : null;
  } catch {
    return null;
  }
}

/** Runs/alerts live in D1; unavailable locally (vite dev) or before setup. */
export async function loadRuns(): Promise<RunRow[] | null> {
  try {
    const { runs } = await getJson<{ runs: RunRow[] }>("/api/admin/runs");
    return Array.isArray(runs) ? runs : null;
  } catch {
    return null;
  }
}

/** Visitor reports, open ones first; null when unavailable. */
export async function loadReports(): Promise<StoredReport[] | null> {
  try {
    const { reports } = await getJson<{ reports: StoredReport[] }>("/api/admin/reports");
    return Array.isArray(reports) ? reports : null;
  } catch {
    return null;
  }
}

export async function markReport(id: string, done: boolean): Promise<boolean> {
  try {
    const res = await fetch("/api/admin/reports", {
      method: "POST",
      credentials: "same-origin",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ id, done }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function loadVisitors(): Promise<VisitorStats | null> {
  try {
    const stats = await getJson<VisitorStats>("/api/admin/visitors");
    return Array.isArray(stats.days) && Array.isArray(stats.months) ? stats : null;
  } catch {
    return null;
  }
}

export async function loadActivity(): Promise<ActivityStats | null> {
  try {
    const stats = await getJson<ActivityStats>("/api/admin/activity");
    return Array.isArray(stats.live) && Array.isArray(stats.weeks) && stats.week && stats.month ? stats : null;
  } catch {
    return null;
  }
}

/** Only the "on the site now" number, refreshed while the Metrics tab is open. */
export async function loadLiveNow(): Promise<number | null> {
  try {
    const { now } = await getJson<{ now: number }>("/api/admin/activity?live=1");
    return typeof now === "number" ? now : null;
  } catch {
    return null;
  }
}

export async function loadAlerts(): Promise<AlertRow[] | null> {
  try {
    const { alerts } = await getJson<{ alerts: AlertRow[] }>("/api/admin/alerts");
    return Array.isArray(alerts) ? alerts : null;
  } catch {
    return null;
  }
}
