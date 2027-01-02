/**
 * Mifrat Worker: short permanent build links + static site.
 *
 * - POST /api/lists      store a build -> { id } (6-char /list/<id>)
 * - GET  /api/lists/:id  fetch a stored build -> { id, build }
 * - POST /api/visit      add one to the anonymous visitor count
 * - POST /api/activity   anonymous live, part-view and build-open counts
 * - POST /api/report     a visitor's report of a wrong spec or a bug
 * - GET  /api/popular    parts used in the most shared builds (off, src/popular.ts)
 * - GET  /list/:id        the app, with the build's own link preview (preview-worker.ts)
 * - GET  /api/preview/:id.jpg  the picture of that preview
 * - every page and file    never reaches us (run_worker_first, see
 *                         wrangler.jsonc) — static assets serve directly.
 * - any other address      no such file: a retired product moves to its new page,
 *                         the rest is the app's own "not found" page
 *
 * Storage: D1 table `lists` (site/migrations/0001_lists.sql). Rows are
 * insert-only - never updated or deleted - so links stay permanent and a
 * fetched build is served as immutable (browser cache, plus the edge Cache
 * API, which only takes effect on a custom domain, not on workers.dev).
 * Identical builds dedupe to one row via the build_hash unique column.
 *
 * Ops (ops-worker.ts): POST /api/ops/event (Nano run reports, bearer
 * token), /admin/* and GET /api/admin/* (password, ADMIN_PASSWORD) and the scheduled()
 * alert cron that sends phone pushes and the 10:00 daily scrape report.
 */

import { countActivity, parseActivity } from "./activity-worker";
import { findRow } from "./scripts/preview-layout.mjs";
import { BUILD_SLOTS } from "./src/build";
import { DEFAULT_ORIGIN, handleAdmin, handleAdminPage, handleEvent, recordAbuse, runCron, type OpsEnv } from "./ops-worker";
import { POPULAR_ENABLED } from "./src/popular";
import { edgeTally, isWorkersDev, rateLimitKey, readBodyCapped, siteKey } from "./shared";
import { buildFacts, findParts, listPage, pictureVersion, previewImage } from "./preview-worker";
import { parseReport, saveReport } from "./report-worker";
import { countVisit, parseVisit, popularParts, type StatsDb } from "./stats-worker";
import {
  canonicalizeListBuild,
  generateListId,
  isValidListId,
  sha256Hex,
  validateListBuild,
} from "./src/lists";
import type { BuildMap } from "./src/state";

// Minimal structural typings for the bindings we use, so this file needs
// no @cloudflare/workers-types dependency. test/worker.test.ts imports this
// module, so `tsc -b` typechecks it against the DOM lib like the client.
interface D1PreparedStatement {
  bind(...values: unknown[]): D1PreparedStatement;
  first<T>(): Promise<T | null>;
  run(): Promise<unknown>;
}

interface D1Database {
  prepare(query: string): D1PreparedStatement;
}

interface AssetBinding {
  fetch(request: Request): Promise<Response>;
}

interface RateLimitBinding {
  limit(options: { key: string }): Promise<{ success: boolean }>;
}

interface EdgeCache {
  match(request: Request): Promise<Response | undefined>;
  put(request: Request, response: Response): Promise<void>;
}

interface WorkerContext {
  waitUntil(promise: Promise<unknown>): void;
}

interface Env extends Omit<OpsEnv, "LISTS_DB" | "ASSETS"> {
  LISTS_DB: D1Database;
  ASSETS: AssetBinding;
  LISTS_RATE_LIMITER?: RateLimitBinding;
}

/** The real D1 binding has `all()` too; the ops routes need it. */
function opsEnv(env: Env): OpsEnv {
  return env as unknown as OpsEnv;
}

interface ScheduledController {
  scheduledTime: number;
  cron: string;
}

const SLOT_ORDER = BUILD_SLOTS.map((s) => s.id);
const VALID_SLOTS = new Set<string>(SLOT_ORDER);
// Valid builds are pure ASCII (slot names + PRODUCT_ID_RE ids), so this
// byte cap admits every build the old 8192-char cap did.
const MAX_BODY_BYTES = 8192;
const ID_ATTEMPTS = 5;
const MAX_VISIT_BYTES = 64;
// Ten ids of up to 200 characters, plus the JSON around them.
const MAX_ACTIVITY_BYTES = 4096;
// Every field at its limit in Hebrew, two bytes a letter.
const MAX_REPORT_BYTES = 8192;
// Abuse guards, cheapest first: header checks, the LISTS_RATE_LIMITER
// binding (approximate, per Cloudflare location) backed by a per-isolate
// limiter, then O(1) D1 growth caps for genuinely new builds. A zone WAF
// rule can sit in front once a custom domain exists; these checks mean
// one missing dashboard rule never means unbounded D1 growth.
// The builder makes a link for every build that settles, so the caps sit well
// above real use yet inside D1's free plan (500 MB per database, 100,000 row
// writes a day): a link takes about 1 KB and 3 row writes.
const MAX_ROWS = 300000;
const MAX_NEW_ROWS_PER_DAY = 10000;
const DAY_MS = 24 * 60 * 60 * 1000;
const MAX_POSTS_PER_IP_PER_MIN = 20;
// Per address and UTC day, so one address cannot spend the site-wide caps above
// or D1's daily writes. Generous, because phones often share an address.
const MAX_PER_IP_PER_DAY = { lists: 500, visit: 500, activity: 600, report: 30 };
// An IPv6 /48 holds 65,536 address keys, so it has a limit of its own. Wider,
// because phones of one mobile provider can share a /48.
const SITE_LIMIT_FACTOR = 4;
const ipHits = new Map<string, number[]>();

// Insert-only rowid table: MAX(rowid) is the row count, and the row
// MAX_NEW_ROWS_PER_DAY - 1 below it is the Nth-newest. Both are single
// b-tree seeks, unlike COUNT(*), which reads every row.
const GROWTH_SQL =
  "SELECT (SELECT MAX(rowid) FROM lists) AS n, " +
  "(SELECT created_at FROM lists WHERE rowid <= (SELECT MAX(rowid) FROM lists) - ? " +
  "ORDER BY rowid DESC LIMIT 1) AS boundary";

// Parity with the static responses (site/public/_headers does not apply
// to Worker-generated responses): same framing policy and CSP. Keep the
// two in sync when either changes.
const SECURITY_HEADERS: Record<string, string> = {
  "x-content-type-options": "nosniff",
  "referrer-policy": "strict-origin-when-cross-origin",
  "permissions-policy": "camera=(), geolocation=(), microphone=()",
  "x-frame-options": "DENY",
  "strict-transport-security": "max-age=31536000; includeSubDomains",
  "content-security-policy":
    "default-src 'self'; img-src 'self' data:; font-src 'self' data:; " +
    "style-src 'self' 'unsafe-inline'; connect-src 'self' " +
    "https://api.frankfurter.dev; script-src 'self'; object-src 'none'; " +
    "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
};

function clientIp(request: Request): string {
  // Cloudflare sets CF-Connecting-IP at the edge and clients cannot forge
  // it. Never fall back to X-Forwarded-For: that header is client-supplied,
  // so an attacker could rotate it and mint a fresh rate-limit budget per
  // request. If the header is missing we are not behind the Cloudflare edge
  // — bucket that traffic together under "unknown" instead of trusting a
  // spoofable header.
  //
  // NOTE: this module must stay free of Node APIs (process.env, require):
  // the Worker runs without nodejs_compat (see site/wrangler.jsonc).
  return request.headers.get("cf-connecting-ip") ?? "unknown";
}

function isRateLimited(key: string, now: number): boolean {
  const windowStart = now - 60_000;
  const hits = (ipHits.get(key) ?? []).filter((t) => t > windowStart);
  // Over the limit the list stops growing, so a flood stays cheap to refuse.
  if (hits.length <= MAX_POSTS_PER_IP_PER_MIN) hits.push(now);
  ipHits.set(key, hits);
  // Bound memory: drop stale entries opportunistically.
  if (ipHits.size > 5000) {
    for (const [k, v] of ipHits) {
      if (v.length === 0 || v[v.length - 1]! <= windowStart) ipHits.delete(k);
    }
  }
  return hits.length > MAX_POSTS_PER_IP_PER_MIN;
}

async function isOverRateLimit(key: string, env: Env): Promise<boolean> {
  if (isRateLimited(key, Date.now())) return true;
  if (!env.LISTS_RATE_LIMITER) return false;
  try {
    const { success } = await env.LISTS_RATE_LIMITER.limit({ key });
    return success === false;
  } catch {
    // Binding unavailable: the per-isolate limiter above still applied.
    return false;
  }
}

async function isOverDailyLimit(kind: keyof typeof MAX_PER_IP_PER_DAY, request: Request): Promise<boolean> {
  const ip = clientIp(request);
  const now = Date.now();
  const limit = MAX_PER_IP_PER_DAY[kind];
  const [address, site] = [rateLimitKey(ip), siteKey(ip)];
  const [own, shared] = await Promise.all([
    edgeTally(`${kind}:${address}`, DAY_MS, now),
    site === address ? null : edgeTally(`${kind}:${site}`, DAY_MS, now),
  ]);
  if (own.count() >= limit || (shared && shared.count() >= limit * SITE_LIMIT_FACTOR)) return true;
  await Promise.all([own.add(), shared?.add()]);
  return false;
}

function isJsonContentType(value: string | null): boolean {
  return value !== null && value.split(";")[0].trim().toLowerCase() === "application/json";
}

// Browsers send Sec-Fetch-Site and/or Origin on every POST; clients that
// send neither (curl, scripts) are not a cross-site risk and pass through.
function isCrossSite(request: Request, url: URL): boolean {
  const site = request.headers.get("sec-fetch-site");
  if (site !== null && site !== "same-origin") return true;
  const origin = request.headers.get("origin");
  return origin !== null && origin !== url.origin;
}

function json(data: unknown, status = 200, cacheImmutable = false): Response {
  const headers: Record<string, string> = {
    "content-type": "application/json",
    ...SECURITY_HEADERS,
  };
  if (cacheImmutable) {
    // Rows are insert-only: a stored build never changes, so a fetched one
    // can be cached at the edge (and in the browser) indefinitely.
    headers["cache-control"] = "public, max-age=31536000, immutable";
  }
  return new Response(JSON.stringify(data), { status, headers });
}

/** 429 with how long to wait: the builder retries a short wait by itself. */
function tooMany(retryAfterSeconds: number): Response {
  const res = json({ error: "try again later" }, 429);
  res.headers.set("retry-after", String(retryAfterSeconds));
  return res;
}

function secondsToUtcMidnight(): number {
  return Math.ceil((DAY_MS - (Date.now() % DAY_MS)) / 1000);
}

/** The visitor gets a generic 500; the reason goes to the Workers logs. */
function storageError(where: string, err: unknown): Response {
  console.error(`[${where}] D1 failed:`, err instanceof Error ? err.message : String(err));
  return json({ error: "storage unavailable" }, 500);
}

function plain(body: string, status: number): Response {
  return new Response(body, { status, headers: SECURITY_HEADERS });
}

function withSecurityHeaders(res: Response): Response {
  const headers = new Headers(res.headers);
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    headers.set(name, value);
  }
  return new Response(res.body, {
    status: res.status,
    statusText: res.statusText,
    headers,
  });
}

function edgeCache(): EdgeCache | undefined {
  return (globalThis as { caches?: { default?: EdgeCache } }).caches?.default;
}

function isUniqueViolation(err: unknown): boolean {
  return (
    err instanceof Error && err.message.includes("UNIQUE constraint failed")
  );
}

function cryptoByte(): () => number {
  const buf = new Uint8Array(1);
  return () => {
    globalThis.crypto.getRandomValues(buf);
    return buf[0];
  };
}

async function handleCreate(request: Request, url: URL, env: Env): Promise<Response> {
  if (!env.LISTS_DB) {
    return json({ error: "storage unavailable" }, 500);
  }

  // Everything up to the body read is header-only, so a cross-site or
  // oversized request costs no rate-limit budget, body bytes or D1 reads.
  if (!isJsonContentType(request.headers.get("content-type"))) {
    return json({ error: "content-type must be application/json" }, 415);
  }
  if (isCrossSite(request, url)) {
    return json({ error: "cross-site request" }, 403);
  }
  // The daily limit needs the edge cache; the app falls back to a long link.
  if (isWorkersDev(url)) return json({ error: "short links are made on mifrat.me" }, 403);
  const declaredLength = Number(request.headers.get("content-length") ?? "0");
  if (declaredLength > MAX_BODY_BYTES) {
    return json({ error: "bad body size" }, 413);
  }

  if (await isOverRateLimit(rateLimitKey(clientIp(request)), env)) {
    recordAbuse();
    return tooMany(60);
  }

  let text: string | null;
  try {
    text = await readBodyCapped(request, MAX_BODY_BYTES);
  } catch {
    return json({ error: "cannot read body" }, 400);
  }
  if (!text) {
    return json({ error: "bad body size" }, 413);
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return json({ error: "body must be JSON" }, 400);
  }

  const validated = validateListBuild(parsed, VALID_SLOTS);
  if (!validated.ok) return json({ error: validated.error }, 400);

  if (await isOverDailyLimit("lists", request)) {
    recordAbuse();
    return tooMany(secondsToUtcMidnight());
  }

  const canonical = canonicalizeListBuild(validated.build, SLOT_ORDER);
  const canonicalJson = JSON.stringify(canonical);
  const hash = await sha256Hex(canonicalJson);

  // Dedupe first: a build that already has a link always gets it back,
  // whatever the growth caps below say.
  try {
    const existing = await env.LISTS_DB.prepare(
      "SELECT id FROM lists WHERE build_hash = ?"
    )
      .bind(hash)
      .first<{ id: string }>();
    if (existing) return json({ id: existing.id }, 200);
  } catch (err) {
    return storageError("lists lookup", err);
  }

  // Growth guards for new rows only: insert-only table with no TTL, so
  // refuse past a lifetime ceiling or a 24 h burst rather than filling D1.
  try {
    const growth = await env.LISTS_DB.prepare(GROWTH_SQL)
      .bind(MAX_NEW_ROWS_PER_DAY - 1)
      .first<{ n: number | null; boundary: string | null }>();
    if (growth && typeof growth.n === "number" && growth.n >= MAX_ROWS) {
      return tooMany(3600);
    }
    if (
      growth &&
      typeof growth.boundary === "string" &&
      Date.parse(growth.boundary) > Date.now() - DAY_MS
    ) {
      return tooMany(3600);
    }
  } catch (err) {
    return storageError("lists growth", err);
  }

  const nextByte = cryptoByte();
  const createdAt = new Date().toISOString();
  for (let attempt = 0; attempt < ID_ATTEMPTS; attempt++) {
    const id = generateListId(nextByte);
    try {
      await env.LISTS_DB.prepare(
        "INSERT INTO lists (id, build, build_hash, created_at) VALUES (?, ?, ?, ?)"
      )
        .bind(id, canonicalJson, hash, createdAt)
        .run();
      return json({ id }, 201);
    } catch (err) {
      if (!isUniqueViolation(err)) return storageError("lists insert", err);
      if (
        err instanceof Error &&
        err.message.includes("lists.build_hash")
      ) {
        // Lost a race with an identical build — return the winner's id.
        try {
          const winner = await env.LISTS_DB.prepare(
            "SELECT id FROM lists WHERE build_hash = ?"
          )
            .bind(hash)
            .first<{ id: string }>();
          if (winner) return json({ id: winner.id }, 200);
        } catch {
          // fall through to generic error below
        }
        return json({ error: "storage unavailable" }, 500);
      }
      // Id collision (or hash race without a readable winner) — retry with
      // a fresh random id.
    }
  }
  return json({ error: "could not allocate id, try again" }, 500);
}

/** Link checkers ask with HEAD before they fetch. */
function isRead(request: Request): boolean {
  return request.method === "GET" || request.method === "HEAD";
}

async function handleGet(
  id: string,
  url: URL,
  env: Env,
  ctx: WorkerContext
): Promise<Response> {
  if (!isValidListId(id)) return json({ error: "bad list id" }, 400);
  const cache = edgeCache();
  // Normalised key: query strings and request headers never fork entries.
  const cacheKey = new Request(`${url.origin}/api/lists/${encodeURIComponent(id)}`);
  if (cache) {
    try {
      const hit = await cache.match(cacheKey);
      if (hit) return hit;
    } catch {
      // A cache failure is never fatal: fall through to D1.
    }
  }
  if (!env.LISTS_DB) return json({ error: "storage unavailable" }, 500);
  let res: Response;
  try {
    const row = await env.LISTS_DB.prepare(
      "SELECT build FROM lists WHERE id = ?"
    )
      .bind(id)
      .first<{ build: string }>();
    if (!row) return json({ error: "not found" }, 404);
    res = json({ id, build: JSON.parse(row.build) }, 200, true);
  } catch (err) {
    return storageError("lists get", err);
  }
  if (cache) ctx.waitUntil(cache.put(cacheKey, res.clone()).catch(() => {}));
  return res;
}

/** The stored build of a link as it appears in a path; null for a bad or unknown id. */
async function storedBuild(rawId: string, url: URL, env: Env, ctx: WorkerContext): Promise<{ id: string; build: BuildMap } | null> {
  try {
    const res = await handleGet(decodeURIComponent(rawId), url, env, ctx);
    return res.ok ? ((await res.json()) as { id: string; build: BuildMap }) : null;
  } catch {
    return null;
  }
}

/**
 * The app for /list/<id>. Chat apps read only this HTML, never run the app, so
 * the build's name, price and picture have to be in it. The build itself goes
 * in too, which saves the app its GET /api/lists request: opening a link costs
 * one Worker request either way. Anything that fails leaves the plain app,
 * which then shows its own "unknown link" or error panel.
 */
async function handleListPage(rawId: string, url: URL, env: Env, ctx: WorkerContext): Promise<Response> {
  const [shell, stored] = await Promise.all([
    env.ASSETS.fetch(new Request(`${url.origin}/app`)),
    storedBuild(rawId, url, env, ctx),
  ]);
  if (!stored || !shell.ok) return withSecurityHeaders(shell);
  let html = await shell.text();
  try {
    const parts = await findParts(stored.build, env.ASSETS, url.origin);
    html = listPage(html, url.origin, stored.id, stored.build, buildFacts(parts));
  } catch (err) {
    console.error("[preview page]", err instanceof Error ? err.message : String(err));
  }
  // The page names this deploy's script files and today's price: always ask again.
  return new Response(html, {
    headers: { ...SECURITY_HEADERS, "content-type": "text/html; charset=utf-8", "cache-control": "no-cache" },
  });
}

async function handlePreviewImage(file: string, url: URL, env: Env, ctx: WorkerContext): Promise<Response> {
  const version = url.searchParams.get("v") ?? "";
  const cache = edgeCache();
  const cacheKey = new Request(`${url.origin}/api/preview/${file}?v=${encodeURIComponent(version)}`);
  try {
    const hit = await cache?.match(cacheKey);
    if (hit) return hit;
  } catch {
    // A cache failure is never fatal: make the picture again.
  }
  const stored = await storedBuild(file.replace(/\.jpg$/, ""), url, env, ctx);
  try {
    if (stored) {
      const parts = await findParts(stored.build, env.ASSETS, url.origin);
      const jpeg = await previewImage(parts, env.ASSETS, url.origin);
      if (jpeg) {
        // The address changes with the price (listPage), so a day of caching is safe.
        const res = new Response(jpeg as BodyInit, {
          headers: { ...SECURITY_HEADERS, "content-type": "image/jpeg", "cache-control": "public, max-age=86400" },
        });
        // Only under its own version: today's picture must not sit under another price's address.
        if (cache && version === pictureVersion(buildFacts(parts))) ctx.waitUntil(cache.put(cacheKey, res.clone()).catch(() => {}));
        return res;
      }
    }
  } catch (err) {
    console.error("[preview image]", err instanceof Error ? err.message : String(err));
  }
  return new Response(null, { status: 302, headers: { ...SECURITY_HEADERS, location: "/og-image.png", "cache-control": "no-store" } });
}

/**
 * Anonymous counts and reports from the site's own pages only; no address or
 * visitor id is stored. `store` answers false when a site-wide limit is reached.
 */
async function handleCount<T>(
  request: Request,
  url: URL,
  env: Env,
  kind: "visit" | "activity" | "report",
  maxBytes: number,
  parse: (input: unknown) => T | null,
  store: (db: StatsDb, value: T, now: Date) => Promise<void | boolean>
): Promise<Response> {
  if (!env.LISTS_DB) return json({ error: "storage unavailable" }, 500);
  if (!isJsonContentType(request.headers.get("content-type"))) {
    return json({ error: "content-type must be application/json" }, 415);
  }
  if (isCrossSite(request, url)) return json({ error: "cross-site request" }, 403);
  // The workers.dev address keeps its own browser storage: counting it too
  // would count the same browser twice.
  // A report must not look sent when it was not.
  if (url.origin !== DEFAULT_ORIGIN && kind === "report") return json({ error: "reports are sent on mifrat.me" }, 403);
  if (url.origin !== DEFAULT_ORIGIN) return new Response(null, { status: 204, headers: SECURITY_HEADERS });
  if (await isOverRateLimit(`${kind}:${rateLimitKey(clientIp(request))}`, env)) {
    return tooMany(60);
  }
  let value: T | null;
  try {
    const text = await readBodyCapped(request, maxBytes);
    value = text ? parse(JSON.parse(text)) : null;
  } catch {
    value = null;
  }
  if (!value) return json({ error: `bad ${kind}` }, 400);
  if (await isOverDailyLimit(kind, request)) return tooMany(secondsToUtcMidnight());
  try {
    const stored = await store(env.LISTS_DB as unknown as StatsDb, value, new Date());
    if (stored === false) return tooMany(secondsToUtcMidnight());
  } catch (err) {
    return storageError(kind, err);
  }
  return new Response(null, { status: 204, headers: SECURITY_HEADERS });
}

/**
 * An address with no file behind it. Product ids change when a shop joins or
 * leaves a product, so old addresses in search results and chats move on for
 * good; an id written with ":" goes to the address that has the file. Anything
 * else is the app with a real 404, which search engines drop.
 */
async function handleMissing(url: URL, env: Env): Promise<Response> {
  // A missing picture or script is not a page.
  if (/\.\w+$/.test(url.pathname) && !url.pathname.startsWith("/p/")) return plain("Not found", 404);
  const product = /^\/p\/[^/]+\/([^/]+)\/?$/.exec(url.pathname);
  if (product) {
    try {
      const segment = decodeURIComponent(product[1]!);
      const id = segment.replaceAll("~", ":");
      const moved = await env.ASSETS.fetch(new Request(`${url.origin}/data/moved.txt`));
      const target = moved.ok ? findRow<string>(await moved.text(), id) : null;
      const path = target ?? (segment.includes(":") ? url.pathname.replace(/%3A|:/gi, "~") : null);
      if (path) return new Response(null, { status: 301, headers: { ...SECURITY_HEADERS, location: path + url.search } });
    } catch {
      // Malformed escapes: no such page.
    }
  }
  const shell = await env.ASSETS.fetch(new Request(`${url.origin}/app`));
  if (!shell.ok) return plain("Not found", 404);
  return withSecurityHeaders(new Response(shell.body, { status: 404, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-cache" } }));
}

/** The query reads every shared build, so the answer is cached for an hour. */
async function handlePopular(url: URL, env: Env, ctx: WorkerContext): Promise<Response> {
  const cache = edgeCache();
  const cacheKey = new Request(`${url.origin}/api/popular`);
  try {
    const hit = await cache?.match(cacheKey);
    if (hit) return hit;
  } catch {
    // A cache failure is never fatal: fall through to D1.
  }
  if (!env.LISTS_DB) return json({ error: "storage unavailable" }, 500);
  let res: Response;
  try {
    res = json(await popularParts(env.LISTS_DB as unknown as StatsDb));
  } catch (err) {
    return storageError("popular", err);
  }
  res.headers.set("cache-control", "public, max-age=600, s-maxage=3600");
  if (cache) ctx.waitUntil(cache.put(cacheKey, res.clone()).catch(() => {}));
  return res;
}

export default {
  async fetch(request: Request, env: Env, ctx: WorkerContext): Promise<Response> {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    if (path === "/api/ops/event") {
      return withSecurityHeaders(await handleEvent(request, opsEnv(env), new Date()));
    }
    if (path.startsWith("/api/admin/")) {
      return withSecurityHeaders(await handleAdmin(path, request, opsEnv(env)));
    }
    // The scrape console: password-protected here (no Cloudflare Access).
    if (path === "/admin" || url.pathname.startsWith("/admin/")) {
      return withSecurityHeaders(await handleAdminPage(request, url, opsEnv(env)));
    }

    if (path === "/api/visit") {
      if (request.method !== "POST") return json({ error: "method not allowed" }, 405);
      return handleCount(request, url, env, "visit", MAX_VISIT_BYTES, parseVisit, countVisit);
    }
    if (path === "/api/activity") {
      if (request.method !== "POST") return json({ error: "method not allowed" }, 405);
      return handleCount(request, url, env, "activity", MAX_ACTIVITY_BYTES, parseActivity, countActivity);
    }
    if (path === "/api/report") {
      if (request.method !== "POST") return json({ error: "method not allowed" }, 405);
      return handleCount(request, url, env, "report", MAX_REPORT_BYTES, parseReport, saveReport);
    }
    if (POPULAR_ENABLED && path === "/api/popular") {
      if (request.method !== "GET") return json({ error: "method not allowed" }, 405);
      return handlePopular(url, env, ctx);
    }

    if (path === "/api/lists") {
      if (request.method !== "POST") {
        return json({ error: "method not allowed" }, 405);
      }
      return handleCreate(request, url, env);
    }

    if (path.startsWith("/api/lists/")) {
      if (request.method !== "GET") {
        return json({ error: "method not allowed" }, 405);
      }
      const raw = path.slice("/api/lists/".length);
      if (!raw || raw.includes("/")) return json({ error: "bad list id" }, 400);
      let id: string;
      try {
        id = decodeURIComponent(raw);
      } catch {
        // Malformed percent-encoding (e.g. /api/lists/%E0%A4%A) throws a
        // URIError; an unhandled throw would surface as a 500.
        return json({ error: "bad list id" }, 400);
      }
      return handleGet(id, url, env, ctx);
    }

    if (path.startsWith("/api/preview/")) {
      if (!isRead(request)) return plain("Method not allowed", 405);
      return handlePreviewImage(path.slice("/api/preview/".length), url, env, ctx);
    }

    if (path === "/list" || path.startsWith("/list/")) {
      if (!isRead(request)) return plain("Method not allowed", 405);
      return handleListPage(path.slice("/list/".length), url, env, ctx);
    }

    if (isRead(request) && path !== "/api" && !path.startsWith("/api/")) return handleMissing(url, env);
    return plain("Not found", 404);
  },

  // Cron Triggers (wrangler.jsonc): console health checks and the sole phone
  // message, the 10:00 Israel daily report.
  async scheduled(controller: ScheduledController, env: Env, ctx: WorkerContext): Promise<void> {
    ctx.waitUntil(runCron(opsEnv(env), new Date(controller.scheduledTime)).then(() => undefined));
  },
};
