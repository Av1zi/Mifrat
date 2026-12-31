/**
 * Ops side of the Worker: findings cron, 10:00 daily report, Nano run events
 * and the admin API. worker.ts routes here; all decisions come from
 * src/ops/rules.ts (shared with the admin page) and every push goes through
 * `push()`, the single ntfy sender.
 *
 * Storage: the existing `mifrat-lists` D1 database (binding LISTS_DB), tables `ops_alerts` (one row per open/closed finding key),
 * `ops_runs` (Nano run reports) and `ops_meta` (daily-report date, abuse
 * window, visitor counts from stats-worker.ts, activity counts from
 * activity-worker.ts, visitor reports from report-worker.ts). See migrations/0002_ops.sql. All writes are bounded: one upsert
 * per changed finding per cron tick, one row per Nano run (pruned at 60
 * days), never per visitor request.
 *
 * Secrets (Worker secrets, never in git): NTFY_TOPIC_URL (https://ntfy.sh/
 * <long random topic>), NTFY_TOKEN (ntfy access token, optional but
 * recommended: ntfy.sh limits anonymous publishers per IP and Workers share
 * egress IPs), OPS_INGEST_TOKEN (the Nano's bearer token), HEALTHCHECK_URL
 * (optional heartbeat pinged after each daily report), ADMIN_PASSWORD (the
 * console login; without it /admin/ stays locked).
 */

import { activityStats, liveNow, pruneActivity } from "./activity-worker";
import { listReports, markReport, openReports, pruneReports } from "./report-worker";
import { edgeTally, isWorkersDev, rateLimitKey, readBodyCapped } from "./shared";
import { visitorStats } from "./stats-worker";
import { dailyReport, type PushMessage } from "./src/ops/report";
import { evaluate, israelParts, runFinding, type Finding, type LiveFacts, type NanoRun, type PipelineRun } from "./src/ops/rules";
import type { OpsChecks, OpsStatus } from "./src/ops/types";
import { CHECKS_SCHEMA, OPS_SCHEMA } from "./src/ops/types";

interface D1PreparedStatement {
  bind(...values: unknown[]): D1PreparedStatement;
  first<T>(): Promise<T | null>;
  run(): Promise<unknown>;
  all<T>(): Promise<{ results: T[] }>;
}

interface D1Database {
  prepare(query: string): D1PreparedStatement;
}

interface AssetBinding {
  fetch(request: Request): Promise<Response>;
}

export interface OpsEnv {
  ASSETS: AssetBinding;
  LISTS_DB?: D1Database;
  NTFY_TOPIC_URL?: string;
  NTFY_TOKEN?: string;
  OPS_INGEST_TOKEN?: string;
  HEALTHCHECK_URL?: string;
  /** Password for /admin/ and /api/admin/* (HTTP Basic, any username). */
  ADMIN_PASSWORD?: string;
  /** Fine-grained GitHub token (this repo, Actions: write) for "Rebuild report". */
  GH_DISPATCH_TOKEN?: string;
  /** Public origin for notification links (default: the request/asset origin). */
  SITE_ORIGIN?: string;
}

export const DEFAULT_ORIGIN = "https://mifrat.me";
/** First Israel hour that tries the daily report (later ticks retry if rejected). */
export const REPORT_HOUR_ISRAEL = 10;
const RUN_RETENTION_DAYS = 60;
const MAX_EVENT_BYTES = 2048;
const MAX_MARK_BYTES = 256;
const EVENT_VENDORS = new Set(["tms", "onepc", "ksp", "tms_eilat", "ksp_eilat", "ksp_detail", "ksp_covers"]);
const OUTCOMES = new Set(["ok", "blocked", "failed", "partial"]);

// ---- abuse counter ----------------------------------------------------------
// Rate-limited /api requests, counted in memory per isolate (no D1 write per
// request: a flood must not be able to spend the D1 quota). The cron reads
// the counter of whichever isolate runs it, so it is a lower bound; a real
// flood hits every isolate and shows up anyway.
let abuseHits = 0;

export function recordAbuse(): void {
  abuseHits++;
}

export function takeAbuseHits(): number {
  const n = abuseHits;
  abuseHits = 0;
  return n;
}

// ---- helpers -----------------------------------------------------------------

function origin(env: OpsEnv): string {
  return (env.SITE_ORIGIN || DEFAULT_ORIGIN).replace(/\/+$/, "");
}

/** Constant-time string compare (token check). */
function sameToken(a: string, b: string): boolean {
  if (a.length !== b.length || a.length === 0) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function json(data: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store", ...headers },
  });
}

/** One ntfy publish (JSON to the server root). Returns whether it was accepted. */
export async function push(env: OpsEnv, msg: PushMessage, fetcher: typeof fetch = fetch): Promise<boolean> {
  if (!env.NTFY_TOPIC_URL) return false;
  let url: URL;
  try {
    url = new URL(env.NTFY_TOPIC_URL);
  } catch {
    return false;
  }
  if (url.protocol !== "https:") return false;
  const topic = url.pathname.replace(/^\/+|\/+$/g, "");
  if (!topic || topic.includes("/")) return false;
  const site = origin(env);
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (env.NTFY_TOKEN) headers.authorization = `Bearer ${env.NTFY_TOKEN}`;
  const body = {
    topic,
    title: msg.title,
    message: msg.message,
    priority: msg.priority,
    tags: msg.tags,
    click: site + msg.click,
    actions: [{ action: "view", label: "Open panel", url: `${site}/admin/`, clear: true }],
  };
  try {
    const res = await fetcher(`${url.origin}/`, { method: "POST", headers, body: JSON.stringify(body) });
    if (!res.ok) {
      // A rejected publish is silent on the phone. Log why (ntfy 42908 =
      // daily message quota: the free tier counts anonymous publishes per
      // visitor IP, and Workers share egress IPs) so `wrangler tail` shows it.
      const retryAfter = res.headers.get("retry-after");
      console.warn(
        `ntfy rejected the push: ${res.status}` +
          (retryAfter ? ` (retry-after ${retryAfter}s)` : "") +
          (env.NTFY_TOKEN ? "" : " (no NTFY_TOKEN: anonymous, shared-IP quota)")
      );
    }
    return res.ok;
  } catch (err) {
    console.warn(`ntfy push failed: ${String(err)}`);
    return false;
  }
}

async function readStatus(env: OpsEnv): Promise<OpsStatus | null> {
  try {
    const res = await env.ASSETS.fetch(new Request(`${origin(env)}/admin/data/status.json`));
    if (!res.ok) return null;
    const status = (await res.json()) as OpsStatus;
    return status && status.schema === OPS_SCHEMA ? status : null;
  } catch {
    return null;
  }
}

/** data/ops/checks.json of the deployed build; null before the first one. */
export async function readChecks(env: OpsEnv): Promise<OpsChecks | null> {
  try {
    const res = await env.ASSETS.fetch(new Request(`${origin(env)}/admin/data/checks.json`));
    if (!res.ok) return null;
    const checks = (await res.json()) as OpsChecks;
    return checks && checks.schema === CHECKS_SCHEMA && Array.isArray(checks.checks) ? checks : null;
  } catch {
    return null;
  }
}

export const NORMALIZE_WORKFLOW = "normalize-and-deploy.yml";

/**
 * The newest completed normalize-and-deploy run on main, from the public
 * Actions API (the repo is public: no token; 2 calls per 30-min tick, well
 * under the 60/hour anonymous limit). null when GitHub does not answer, so a
 * GitHub hiccup never reads as a pipeline failure.
 */
export async function latestNormalizeRun(env: OpsEnv, fetcher: typeof fetch): Promise<PipelineRun | null> {
  const headers: Record<string, string> = {
    accept: "application/vnd.github+json",
    "x-github-api-version": "2022-11-28",
    "user-agent": "mifrat-worker",
  };
  if (env.GH_DISPATCH_TOKEN) headers.authorization = `Bearer ${env.GH_DISPATCH_TOKEN}`;
  const api = `https://api.github.com/repos/${GH_REPO}/actions`;
  try {
    const res = await fetcher(`${api}/workflows/${NORMALIZE_WORKFLOW}/runs?branch=main&status=completed&per_page=1`, { headers });
    if (!res.ok) return null;
    const body = (await res.json()) as {
      workflow_runs?: { id: number; conclusion: string | null; updated_at: string; html_url: string }[];
    };
    const latest = body.workflow_runs?.[0];
    if (!latest?.conclusion) return null;
    const run: PipelineRun = { conclusion: latest.conclusion, at: latest.updated_at, url: latest.html_url };
    if (latest.conclusion === "failure") {
      try {
        const jobs = await fetcher(`${api}/runs/${latest.id}/jobs`, { headers });
        if (jobs.ok) {
          const data = (await jobs.json()) as {
            jobs?: { conclusion: string | null; steps?: { name: string; conclusion: string | null }[] }[];
          };
          const step = data.jobs?.flatMap((j) => j.steps ?? []).find((s) => s.conclusion === "failure");
          if (step) run.failedStep = step.name;
        }
      } catch {
        // The step name is a nicety; the failure itself is known.
      }
    }
    return run;
  } catch {
    return null;
  }
}

async function liveFacts(env: OpsEnv, fetcher: typeof fetch): Promise<LiveFacts> {
  const facts: LiveFacts = { abuseHits: takeAbuseHits() };
  // Check the public catalog route instead of reading the packaged asset.
  const probePath = "/data/site/meta.json";
  facts.siteOk = false;
  facts.siteProbeFailure = `GET ${probePath} did not return a response.`;
  try {
    const response = await fetcher(`${origin(env)}${probePath}`, { cf: { cacheTtl: 0 } } as RequestInit);
    if (response.status === 200) {
      facts.siteProbeFailure = `GET ${probePath} returned invalid catalog metadata.`;
      const meta = (await response.json()) as { generated_at?: string } | null;
      if (typeof meta?.generated_at === "string" && Number.isFinite(Date.parse(meta.generated_at))) {
        facts.siteOk = true;
        facts.siteProbeFailure = undefined;
        facts.deployedCatalogAt = meta.generated_at;
      }
    } else {
      facts.siteProbeFailure = `GET ${probePath} returned HTTP ${response.status}.`;
    }
  } catch {
    // Keep the failure detail from the stage that could not complete.
  }
  facts.normalizeRun = await latestNormalizeRun(env, fetcher);
  if (env.LISTS_DB) {
    try {
      const { results } = await env.LISTS_DB.prepare(
        "SELECT vendor, at, ok, outcome, detail FROM ops_runs WHERE id IN " +
          "(SELECT MAX(id) FROM ops_runs GROUP BY vendor)"
      ).all<{ vendor: string; at: string; ok: number; outcome: string; detail: string | null }>();
      facts.nanoRuns = {};
      for (const r of results) {
        facts.nanoRuns[r.vendor] = { vendor: r.vendor, at: r.at, ok: !!r.ok, outcome: r.outcome, detail: r.detail ?? undefined };
      }
    } catch {
      // A D1 hiccup only drops the Nano facts for one tick.
    }
  }
  return facts;
}

interface AlertRow {
  key: string;
  severity: string;
  title: string;
  detail: string;
  opened_at: string;
  last_push: string | null;
  closed_at: string | null;
}

/**
 * Keep findings current in the admin console without sending notifications.
 * The daily report is the only phone message, including for urgent findings.
 */
export async function syncAlerts(
  env: OpsEnv,
  findings: Finding[],
  now: Date,
  resolveMissing = true
): Promise<void> {
  if (!env.LISTS_DB) return;
  const db = env.LISTS_DB;
  const { results: open } = await db
    .prepare("SELECT key, severity, title, detail, opened_at, last_push, closed_at FROM ops_alerts WHERE closed_at IS NULL")
    .all<AlertRow>();
  const openByKey = new Map(open.map((r) => [r.key, r]));
  const at = now.toISOString();

  for (const f of findings) {
    const row = openByKey.get(f.key);
    openByKey.delete(f.key);
    if (!row) {
      await db
        .prepare(
          "INSERT INTO ops_alerts (key, severity, title, detail, opened_at, last_push, closed_at) " +
            "VALUES (?, ?, ?, ?, ?, ?, NULL) ON CONFLICT(key) DO UPDATE SET severity = excluded.severity, " +
            "title = excluded.title, detail = excluded.detail, opened_at = excluded.opened_at, " +
            "last_push = excluded.last_push, closed_at = NULL"
        )
        .bind(f.key, f.severity, f.title, f.detail, at, null)
        .run();
      continue;
    }
    if (row.severity !== f.severity || row.title !== f.title || row.detail !== f.detail) {
      await db
        .prepare("UPDATE ops_alerts SET severity = ?, title = ?, detail = ? WHERE key = ?")
        .bind(f.severity, f.title, f.detail, f.key)
        .run();
    }
  }

  // Whatever is still open was not found this tick: resolved.
  for (const row of resolveMissing ? openByKey.values() : []) {
    // Close silently, including alerts pushed before the daily-only policy.
    await db.prepare("UPDATE ops_alerts SET closed_at = ? WHERE key = ?").bind(at, row.key).run();
  }
}

/**
 * The daily report: once per Israel date, from 10:00 on. The first attempt is
 * the 10:00 tick; if ntfy rejects it (quota, outage) every later tick retries
 * until it is delivered, because a report that never arrives is the failure
 * that matters. A new day starts fresh, so yesterday's report is never sent.
 */
export async function maybeDailyReport(
  env: OpsEnv,
  status: OpsStatus | null,
  findings: Finding[],
  now: Date,
  fetcher: typeof fetch = fetch
): Promise<PushMessage | null> {
  const { date, hour } = israelParts(now);
  if (hour < REPORT_HOUR_ISRAEL || !env.LISTS_DB) return null;
  const done = await env.LISTS_DB.prepare("SELECT value FROM ops_meta WHERE name = 'daily_report'")
    .first<{ value: string }>();
  if (done?.value === date) return null;
  // The report still goes out when the count cannot be read.
  const waiting = await openReports(env.LISTS_DB).catch(() => 0);
  const msg: PushMessage = status ? dailyReport(status, findings, now, waiting) : {
    title: `Mifrat daily report · ${date} · report unavailable`,
    message: `${NO_STATUS.title}\n${NO_STATUS.detail}\nCheck the admin console for details.`,
    priority: 3,
    tags: ["warning"],
    click: "/admin/",
  };
  if (!(await push(env, msg, fetcher))) return null;
  await env.LISTS_DB.prepare(
    "INSERT INTO ops_meta (name, value) VALUES ('daily_report', ?) " +
      "ON CONFLICT(name) DO UPDATE SET value = excluded.value"
  )
    .bind(date)
    .run();
  if (env.HEALTHCHECK_URL) {
    try {
      await fetcher(env.HEALTHCHECK_URL, { method: "POST", body: date });
    } catch {
      // The heartbeat's absence is what alerts; nothing to do here.
    }
  }
  return msg;
}

/** Report a pipeline that has no status file at all (first deploy, broken copy). */
const NO_STATUS: Finding = {
  key: "report-missing",
  severity: "high",
  title: "Ops report missing on the site",
  detail: "/admin/data/status.json did not load: copy-data or the ops report step may be broken.",
};

export async function runCron(env: OpsEnv, now: Date, fetcher: typeof fetch = fetch): Promise<{
  findings: Finding[];
  sent: PushMessage[];
  report: PushMessage | null;
}> {
  const status = await readStatus(env);
  const live = { ...(await liveFacts(env, fetcher)), checks: await readChecks(env) };
  const findings = status ? evaluate(status, now, live) : [NO_STATUS];
  await syncAlerts(env, findings, now);
  const report = await maybeDailyReport(env, status, findings, now, fetcher);
  if (env.LISTS_DB) {
    const cutoff = new Date(now.getTime() - RUN_RETENTION_DAYS * 86_400_000).toISOString();
    try {
      await env.LISTS_DB.prepare("DELETE FROM ops_runs WHERE at < ?").bind(cutoff).run();
    } catch {
      // Retention is best-effort.
    }
    try {
      await pruneActivity(env.LISTS_DB, now);
    } catch {
      // Retention is best-effort.
    }
    try {
      await pruneReports(env.LISTS_DB, now);
    } catch {
      // Retention is best-effort.
    }
  }
  return { findings, sent: [], report };
}

// ---- HTTP: Nano run events + admin API ----------------------------------------

/** POST /api/ops/event from the Nano: {vendor, ok, outcome, detail?, items?}. */
export async function handleEvent(request: Request, env: OpsEnv, now: Date): Promise<Response> {
  if (request.method !== "POST") return json({ error: "method not allowed" }, 405);
  const token = env.OPS_INGEST_TOKEN || "";
  const auth = request.headers.get("authorization") || "";
  if (!token || !sameToken(auth, `Bearer ${token}`)) return json({ error: "unauthorized" }, 401);
  if (!env.LISTS_DB) return json({ error: "storage unavailable" }, 500);
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > MAX_EVENT_BYTES) return json({ error: "too large" }, 413);
  // Streamed byte cap (never buffer a hostile body whole); the cap counts
  // BYTES via readBodyCapped, not UTF-16 code units.
  const text = await readBodyCapped(request, MAX_EVENT_BYTES);
  if (text === null) return json({ error: "too large" }, 413);
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return json({ error: "body must be JSON" }, 400);
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    return json({ error: "bad event" }, 400);
  }
  const body = parsed as Record<string, unknown>;
  // Shape is validated, never coerced: String(["tms"])/Number("12") must not
  // smuggle wrong-typed fields past the allowlists.
  const vendor = body.vendor;
  const outcome = body.outcome;
  if (
    typeof vendor !== "string" ||
    typeof outcome !== "string" ||
    !EVENT_VENDORS.has(vendor) ||
    !OUTCOMES.has(outcome)
  ) {
    return json({ error: "bad event" }, 400);
  }
  const ok = outcome === "ok";
  const detail = typeof body.detail === "string" ? body.detail.slice(0, 500) : null;
  let items: number | null = null;
  if (body.items !== undefined && body.items !== null) {
    if (typeof body.items !== "number" || !Number.isFinite(body.items) || body.items < 0) {
      return json({ error: "bad event" }, 400);
    }
    items = Math.trunc(body.items);
  }
  const at = now.toISOString();
  await env.LISTS_DB.prepare(
    "INSERT INTO ops_runs (vendor, at, ok, outcome, detail, items) VALUES (?, ?, ?, ?, ?, ?)"
  )
    .bind(vendor, at, ok ? 1 : 0, outcome, detail, items)
    .run();
  // Show a block in the console immediately, but notify only in the daily report.
  if (outcome === "blocked") {
    const run: NanoRun = { vendor, at, ok, outcome, detail: detail ?? undefined };
    const finding = runFinding(run)!;
    // This is one event, not a full health evaluation: do not resolve other
    // vendors' open alerts merely because they were absent from this request.
    await syncAlerts(env, [finding], now, false).catch(() => undefined);
  }
  return json({ ok: true }, 201);
}

// ---- admin login (HTTP Basic, no Cloudflare Access) ---------------------------
// Owner 2026-11-12: Zero Trust asks for a card, so the Worker guards /admin/*
// and /api/admin/* itself. The browser asks for the password once and
// remembers it for the session. No ADMIN_PASSWORD secret = everything
// refused (locked by default). Wrong guesses are rate-limited per IP.

const REALM = 'Basic realm="Mifrat scrape console", charset="UTF-8"';
const MAX_FAILS_PER_10_MIN = 10;
const FAIL_WINDOW_MS = 600_000;
// Keyed by rateLimitKey (IPv6 by /64) like the lists limiter: keying on the
// raw address let one host rotate through 2^64 sources in a /64 and never
// trip the limit. Counted per data centre (edgeTally in shared.ts).

/** null = authorized; otherwise the refusal to send. */
export async function adminAuth(request: Request, env: OpsEnv, now = Date.now()): Promise<Response | null> {
  // Wrong passwords cannot be counted across isolates on workers.dev.
  const url = new URL(request.url);
  if (isWorkersDev(url)) {
    return new Response(null, { status: 302, headers: { location: `${origin(env)}/admin/`, "cache-control": "no-store" } });
  }
  const password = env.ADMIN_PASSWORD || "";
  const ip = rateLimitKey(request.headers.get("cf-connecting-ip") ?? "unknown");
  if (!password) return new Response("Admin is locked: set the ADMIN_PASSWORD Worker secret.", { status: 403, headers: { "cache-control": "no-store" } });
  const failures = await edgeTally(`admin:${ip}`, FAIL_WINDOW_MS, now);
  if (failures.count() >= MAX_FAILS_PER_10_MIN) return new Response("Too many attempts, try again in 10 minutes.", { status: 429, headers: { "cache-control": "no-store", "retry-after": "600" } });
  const header = request.headers.get("authorization") || "";
  let given = "";
  if (header.startsWith("Basic ")) {
    try {
      // The realm declares charset="UTF-8", so browsers send UTF-8 bytes;
      // atob alone yields a Latin-1 string that could never match a
      // non-ASCII password. Decode the bytes as UTF-8.
      const bytes = Uint8Array.from(atob(header.slice(6).trim()), (c) => c.charCodeAt(0));
      const decoded = new TextDecoder().decode(bytes);
      given = decoded.slice(decoded.indexOf(":") + 1); // any username
    } catch {
      given = "";
    }
  }
  if (sameToken(given, password)) return null;
  if (header) await failures.add();
  return new Response("Password required.", {
    status: 401,
    headers: { "www-authenticate": REALM, "cache-control": "no-store" },
  });
}

/** GET /admin/* (the console page + its data): password, then the static asset. */
export async function handleAdminPage(request: Request, url: URL, env: OpsEnv): Promise<Response> {
  if (request.method !== "GET" && request.method !== "HEAD") return json({ error: "method not allowed" }, 405);
  const refused = await adminAuth(request, env);
  if (refused) return refused;
  // Never hand memory/other files out: only the page, its three data files.
  const path = url.pathname;
  const allowed = path === "/admin" || path === "/admin/" || path === "/admin/index.html" ||
    path === "/admin/data/status.json" || path === "/admin/data/changes.json" ||
    path === "/admin/data/checks.json" || path === "/admin/data/qa.json" ||
    path === "/admin/data/spec_report.json";
  if (!allowed) return new Response("Not found", { status: 404 });
  const target = path === "/admin" ? new URL("/admin/", url) : url;
  const res = await env.ASSETS.fetch(new Request(target.toString(), { method: request.method }));
  const headers = new Headers(res.headers);
  headers.set("cache-control", "private, no-store");
  headers.set("x-robots-tag", "noindex, nofollow");
  return new Response(res.body, { status: res.status, headers });
}

// ---- "Rebuild report" button --------------------------------------------------
export const GH_REPO = "Av1zi/Mifrat";
export const GH_WORKFLOW = "ops-report.yml";
/** One rebuild per this long (a run takes ~2 min, the deploy after it ~2). */
export const REBUILD_COOLDOWN_MS = 5 * 60_000;
let lastRebuild = 0;

/** Test hook: forget the cooldown. */
export function resetRebuildCooldown(): void {
  lastRebuild = 0;
}

/** The browser resends the admin password by itself, so other sites must be refused. */
function crossSite(request: Request): Response | null {
  const origin = request.headers.get("origin");
  const site = request.headers.get("sec-fetch-site");
  return (site !== null && site !== "same-origin") || (origin !== null && origin !== new URL(request.url).origin)
    ? json({ error: "cross-site request" }, 403)
    : null;
}

/**
 * POST /api/admin/rebuild: dispatch ops-report.yml (it regenerates data/ops
 * and pushes; the push redeploys the site). Needs GH_DISPATCH_TOKEN, a
 * fine-grained token for this repo only with "Actions: Read and write".
 */
async function handleRebuild(request: Request, env: OpsEnv, fetcher: typeof fetch): Promise<Response> {
  const foreign = crossSite(request);
  if (foreign) return foreign;
  if (!env.GH_DISPATCH_TOKEN) {
    return json({ error: "Set the GH_DISPATCH_TOKEN Worker secret to enable this button (docs/ops-alerts.md)." }, 501);
  }
  const now = Date.now();
  if (now - lastRebuild < REBUILD_COOLDOWN_MS) {
    return json({ error: "A rebuild was started less than 5 minutes ago.", retry_in_s: Math.ceil((REBUILD_COOLDOWN_MS - (now - lastRebuild)) / 1000) }, 429);
  }
  let res: Response;
  try {
    res = await fetcher(`https://api.github.com/repos/${GH_REPO}/actions/workflows/${GH_WORKFLOW}/dispatches`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.GH_DISPATCH_TOKEN}`,
        accept: "application/vnd.github+json",
        "x-github-api-version": "2022-11-28",
        "user-agent": "mifrat-worker",
        "content-type": "application/json",
      },
      body: JSON.stringify({ ref: "main" }),
    });
  } catch {
    return json({ error: "GitHub did not answer." }, 502);
  }
  if (res.status !== 204 && res.status !== 200) {
    return json({ error: `GitHub refused the dispatch (HTTP ${res.status}). Check the token's repository and Actions permission.` }, 502);
  }
  lastRebuild = now;
  return json({ ok: true, started_at: new Date(now).toISOString() }, 202);
}

/** POST /api/admin/reports: mark one report handled, or open it again. */
async function handleMark(request: Request, env: OpsEnv): Promise<Response> {
  const foreign = crossSite(request);
  if (foreign) return foreign;
  if (!env.LISTS_DB) return json({ error: "storage unavailable" }, 500);
  let input: unknown;
  try {
    input = JSON.parse((await readBodyCapped(request, MAX_MARK_BYTES)) ?? "");
  } catch {
    return json({ error: "body must be JSON" }, 400);
  }
  const status = await markReport(env.LISTS_DB, input, new Date());
  return json(status === 200 ? { ok: true } : { error: status === 404 ? "no such report" : "bad request" }, status);
}

/** /api/admin/{runs,alerts,visitors,activity,reports} (GET), /api/admin/{rebuild,reports} (POST), same password as the page. */
export async function handleAdmin(path: string, request: Request, env: OpsEnv, fetcher: typeof fetch = fetch): Promise<Response> {
  if (path === "/api/admin/rebuild") {
    if (request.method !== "POST") return json({ error: "method not allowed" }, 405);
    const refused = await adminAuth(request, env);
    if (refused) return refused;
    return handleRebuild(request, env, fetcher);
  }
  const marking = path === "/api/admin/reports" && request.method === "POST";
  if (request.method !== "GET" && !marking) return json({ error: "method not allowed" }, 405);
  const refused = await adminAuth(request, env);
  if (refused) return refused;
  if (marking) return handleMark(request, env);
  if (!env.LISTS_DB) return json({ error: "storage unavailable" }, 500);
  if (path === "/api/admin/runs") {
    const { results } = await env.LISTS_DB.prepare(
      "SELECT vendor, at, ok, outcome, detail, items FROM ops_runs ORDER BY id DESC LIMIT 200"
    ).all();
    return json({ runs: results });
  }
  if (path === "/api/admin/visitors") return json(await visitorStats(env.LISTS_DB));
  if (path === "/api/admin/reports") return json({ reports: await listReports(env.LISTS_DB) });
  if (path === "/api/admin/activity") {
    const now = new Date();
    const liveOnly = new URL(request.url).searchParams.has("live");
    return json(liveOnly ? { now: await liveNow(env.LISTS_DB, now) } : await activityStats(env.LISTS_DB, now));
  }
  if (path === "/api/admin/alerts") {
    const { results } = await env.LISTS_DB.prepare(
      "SELECT key, severity, title, detail, opened_at, last_push, closed_at FROM ops_alerts " +
        "ORDER BY COALESCE(closed_at, '9999') DESC, opened_at DESC LIMIT 200"
    ).all();
    return json({ alerts: results });
  }
  return json({ error: "not found" }, 404);
}
