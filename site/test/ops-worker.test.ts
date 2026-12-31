import { describe, expect, it } from "vitest";
import {
  adminAuth,
  handleAdmin,
  handleAdminPage,
  handleEvent,
  push,
  recordAbuse,
  resetRebuildCooldown,
  runCron,
  takeAbuseHits,
  type OpsEnv,
} from "../ops-worker";
import type { OpsChecks, OpsCrawl, OpsStatus } from "../src/ops/types";
import worker from "../worker";

// ---- fakes -----------------------------------------------------------------

interface AlertRow {
  key: string;
  severity: string;
  title: string;
  detail: string;
  opened_at: string;
  last_push: string | null;
  closed_at: string | null;
}

/** In-memory D1 implementing exactly the statements ops-worker issues. */
function fakeDb() {
  const alerts = new Map<string, AlertRow>();
  const runs: {
    id: number;
    vendor: string;
    at: string;
    ok: number;
    outcome: string;
    detail: string | null;
    items: number | null;
  }[] = [];
  const meta = new Map<string, string>();
  const sql: string[] = [];

  function exec(query: string, args: unknown[]): { first?: unknown; all?: unknown[] } {
    if (
      query.startsWith(
        "SELECT key, severity, title, detail, opened_at, last_push, closed_at FROM ops_alerts WHERE closed_at IS NULL"
      )
    ) {
      return { all: [...alerts.values()].filter((a) => a.closed_at === null) };
    }
    if (query.startsWith("INSERT INTO ops_alerts")) {
      const [key, severity, title, detail, opened_at, last_push] = args as string[];
      alerts.set(key, {
        key,
        severity,
        title,
        detail,
        opened_at,
        last_push: last_push ?? null,
        closed_at: null,
      });
      return {};
    }
    if (query.startsWith("UPDATE ops_alerts SET severity")) {
      const [severity, title, detail, key] = args as string[];
      Object.assign(alerts.get(key)!, { severity, title, detail });
      return {};
    }
    if (query.startsWith("UPDATE ops_alerts SET closed_at")) {
      const [at, key] = args as string[];
      alerts.get(key)!.closed_at = at;
      return {};
    }
    if (query.startsWith("SELECT vendor, at, ok, outcome, detail FROM ops_runs WHERE id IN")) {
      const latest = new Map<string, (typeof runs)[number]>();
      for (const r of runs) latest.set(r.vendor, r);
      return { all: [...latest.values()] };
    }
    if (query.startsWith("INSERT INTO ops_runs")) {
      const [vendor, at, ok, outcome, detail, items] = args as [
        string,
        string,
        number,
        string,
        string | null,
        number | null,
      ];
      runs.push({ id: runs.length + 1, vendor, at, ok, outcome, detail, items });
      return {};
    }
    if (query.startsWith("DELETE FROM ops_runs WHERE at < ?")) {
      const cutoff = args[0] as string;
      for (let i = runs.length - 1; i >= 0; i--) if (runs[i].at < cutoff) runs.splice(i, 1);
      return {};
    }
    if (query === "SELECT value FROM ops_meta WHERE name = 'daily_report'") {
      const value = meta.get("daily_report");
      return { first: value === undefined ? null : { value } };
    }
    if (query.startsWith("INSERT INTO ops_meta")) {
      meta.set("daily_report", args[0] as string);
      return {};
    }
    if (query.startsWith("SELECT vendor, at, ok, outcome, detail, items FROM ops_runs ORDER BY")) {
      return { all: [...runs].reverse() };
    }
    if (
      query.startsWith(
        "SELECT key, severity, title, detail, opened_at, last_push, closed_at FROM ops_alerts ORDER BY"
      )
    ) {
      return { all: [...alerts.values()] };
    }
    throw new Error(`unexpected SQL: ${query}`);
  }

  return {
    alerts,
    runs,
    meta,
    sql,
    prepare(query: string) {
      sql.push(query);
      let args: unknown[] = [];
      const stmt = {
        bind(...values: unknown[]) {
          args = values;
          return stmt;
        },
        async first<T>() {
          return (exec(query, args).first ?? null) as T | null;
        },
        async run() {
          exec(query, args);
          return { success: true };
        },
        async all<T>() {
          return { results: (exec(query, args).all ?? []) as T[] };
        },
      };
      return stmt;
    },
  };
}

function crawl(vendor: string, start: string, extra: Partial<OpsCrawl> = {}): OpsCrawl {
  return {
    vendor,
    file_day: start.slice(0, 10),
    start,
    end: start,
    rows: 2000,
    keys: 2000,
    crawls_in_file: 1,
    misfiled: false,
    outside_window: false,
    suspect: null,
    baseline: false,
    onboarding: false,
    new: 1,
    missing: 0,
    gone: 0,
    returned: 0,
    price_changes: 0,
    ...extra,
  };
}

function healthyStatus(overrides: Partial<Record<string, OpsCrawl[]>> = {}): OpsStatus {
  return {
    schema: 1,
    generated_at: "2026-11-12T05:30:00+00:00",
    window_days: 60,
    vendors: [
      {
        id: "tms",
        label: "TMS",
        host: "home",
        active: true,
        min_rows: 1800,
        due_utc: "04:00",
        dropped: null,
      },
      {
        id: "ivory",
        label: "Ivory",
        host: "cloud",
        active: true,
        min_rows: 500,
        due_utc: "06:00",
        dropped: null,
      },
    ],
    first_snapshot: {},
    crawls: {
      tms: [crawl("tms", "2026-11-11T21:40:00+00:00")],
      ivory: [crawl("ivory", "2026-11-12T02:10:00+00:00", { keys: 620 })],
      ...overrides,
    } as Record<string, OpsCrawl[]>,
    catalog: {
      generated_at: "2026-11-12T05:25:00+00:00",
      products: 4396,
      listings: 7075,
      skipped_vendors: [],
      review_queue: 0,
      vendors: {},
      categories: {},
      qa: {},
      spec_counts: {},
    },
  };
}

interface Sent {
  url: string;
  headers: Record<string, string>;
  body: Record<string, unknown>;
}

interface FakeRun {
  conclusion: string;
  updated_at: string;
  failedStep?: string;
}

function setup(
  status: OpsStatus | null = healthyStatus(),
  opts: { siteOk?: boolean; normalize?: FakeRun | "down" } = {}
) {
  const db = fakeDb();
  const pushes: Sent[] = [];
  const pings: string[] = [];
  let currentStatus = status;
  let currentChecks: OpsChecks | null = null;
  const env: OpsEnv = {
    LISTS_DB: db,
    NTFY_TOPIC_URL: "https://ntfy.sh/mifrat-test-topic-0123456789",
    NTFY_TOKEN: "tk_test",
    OPS_INGEST_TOKEN: "nano-secret-token",
    HEALTHCHECK_URL: "https://hc-ping.example/abc",
    ASSETS: {
      async fetch(request: Request) {
        const asset = new URL(request.url).pathname;
        if (asset === "/admin/data/status.json" && currentStatus) {
          return new Response(JSON.stringify(currentStatus));
        }
        if (asset === "/admin/data/checks.json" && currentChecks) {
          return new Response(JSON.stringify(currentChecks));
        }
        if (asset === "/admin/data/qa.json" || asset === "/admin/data/spec_report.json") {
          return new Response("{}");
        }
        return new Response("not found", { status: 404 });
      },
    },
  };
  const fetcher = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "https://ntfy.sh/") {
      pushes.push({
        url,
        headers: Object.fromEntries(new Headers(init?.headers).entries()),
        body: JSON.parse(String(init?.body)),
      });
      return new Response("{}", { status: 200 });
    }
    if (url.endsWith("/data/site/meta.json")) {
      if (opts.siteOk === false) return new Response("down", { status: 503 });
      return new Response(JSON.stringify({ generated_at: "2026-11-12T05:25:00+00:00" }));
    }
    if (url === "https://hc-ping.example/abc") {
      pings.push(String(init?.body));
      return new Response("OK");
    }
    const actions = "https://api.github.com/repos/Av1zi/Mifrat/actions";
    if (url.startsWith(`${actions}/workflows/normalize-and-deploy.yml/runs?`)) {
      if (opts.normalize === "down") return new Response("rate limited", { status: 403 });
      const run = opts.normalize ?? { conclusion: "success", updated_at: "2026-11-12T05:28:00Z" };
      return new Response(
        JSON.stringify({ workflow_runs: [{ id: 7, html_url: "https://github.com/run/7", ...run }] })
      );
    }
    if (url === `${actions}/runs/7/jobs`) {
      const step = opts.normalize !== "down" ? opts.normalize?.failedStep : undefined;
      return new Response(
        JSON.stringify({
          jobs: [
            {
              conclusion: "failure",
              steps: [
                { name: "Set up job", conclusion: "success" },
                { name: step ?? "?", conclusion: "failure" },
              ],
            },
          ],
        })
      );
    }
    throw new Error(`unexpected fetch ${url}`);
  }) as typeof fetch;
  return {
    db,
    env,
    pushes,
    pings,
    fetcher,
    setStatus(s: OpsStatus | null) {
      currentStatus = s;
    },
    setChecks(c: OpsChecks | null) {
      currentChecks = c;
    },
    cron(at: string) {
      return runCron(env, new Date(at), fetcher);
    },
  };
}

// 2026-11-12 is winter time (UTC+2): 08:00 UTC = 10:00 Israel.
const TEN_AM = "2026-11-12T08:00:00Z";

describe("ops cron: daily report", () => {
  it("sends once at 10:00 Israel, silent when all OK, and pings the heartbeat", async () => {
    const t = setup();
    const first = await t.cron(TEN_AM);
    expect(first.report?.priority).toBe(2);
    expect(t.pushes).toHaveLength(1);
    expect(t.pushes[0].body).toMatchObject({ topic: "mifrat-test-topic-0123456789", priority: 2 });
    expect(t.pushes[0].headers.authorization).toBe("Bearer tk_test");
    expect(String(t.pushes[0].body.click)).toBe("https://mifrat.me/admin/");
    expect(t.pings).toEqual(["2026-11-12"]);

    // The 10:30 tick (same Israel date) does not repeat it.
    await t.cron("2026-11-12T08:30:00Z");
    expect(t.pushes).toHaveLength(1);
  });

  it("waits for 10:00 Israel and never sends an earlier day's report", async () => {
    const t = setup();
    await t.cron("2026-11-12T07:30:00Z"); // 09:30 Israel: too early
    expect(t.pushes).toHaveLength(0);
    // The next day starts with nothing delivered for 11-13; 08:00 Israel is
    // still too early, and the 11-12 report is not sent late.
    await t.cron("2026-11-13T06:00:00Z");
    expect(t.pushes).toHaveLength(0);
    const r = await t.cron("2026-11-13T09:00:00Z"); // 11:00 Israel: 11-13's own report
    expect(r.report?.title).toContain("Fri 13/11");
    expect(t.pushes).toHaveLength(1);
  });

  it("summer time: 07:00 UTC is 10:00 Israel", async () => {
    const summer = healthyStatus({
      tms: [crawl("tms", "2026-07-11T21:40:00+00:00")],
      ivory: [crawl("ivory", "2026-07-12T02:10:00+00:00", { keys: 620 })],
    });
    summer.generated_at = "2026-07-12T05:30:00+00:00";
    summer.catalog.generated_at = "2026-07-12T05:25:00+00:00";
    const t = setup(summer);
    await t.cron("2026-07-12T06:30:00Z"); // 09:30 Israel
    expect(t.pushes).toHaveLength(0);
    const r = await t.cron("2026-07-12T07:00:00Z");
    expect(r.report).not.toBeNull();
  });

  it("a missing scrape makes the report buzz (priority 3)", async () => {
    const t = setup(
      healthyStatus({ ivory: [crawl("ivory", "2026-11-09T02:10:00+00:00", { keys: 620 })] })
    );
    const r = await t.cron(TEN_AM);
    expect(r.report?.priority).toBe(3);
    expect(String(r.report?.message)).toContain("❌ Ivory");
    expect(t.pushes).toHaveLength(1);
    await t.cron("2026-11-12T08:30:00Z");
    expect(t.pushes).toHaveLength(1);
  });

  it("reports the catalog probe's HTTP status in the uptime alert", async () => {
    const t = setup(healthyStatus(), { siteOk: false });
    const result = await t.cron("2026-11-12T07:30:00Z");
    expect(result.findings.find((finding) => finding.key === "site-down")?.detail).toBe(
      "GET /data/site/meta.json returned HTTP 503."
    );
  });

  it("bundles urgent findings and check warnings into one daily message", async () => {
    const t = setup(healthyStatus(), { siteOk: false });
    t.setChecks({
      schema: 1,
      generated_at: "2026-11-12T05:28:00+00:00",
      night: "2026-11-12",
      suite: "publish",
      escalate_nights: 3,
      blocked: false,
      checks: [
        {
          name: "ledgers",
          level: "quality",
          title: "Ledgers point at live data",
          status: "warn",
          exit: 1,
          seconds: 1,
          since: "2026-11-10T05:28:00+00:00",
          nights: 3,
          detail: "Ledger warning",
        },
      ],
    });
    await handleEvent(
      new Request("https://x/api/ops/event", {
        method: "POST",
        headers: { authorization: "Bearer nano-secret-token" },
        body: JSON.stringify({ vendor: "ksp", outcome: "blocked" }),
      }),
      t.env,
      new Date("2026-11-12T01:00:00Z")
    );
    expect(t.pushes).toHaveLength(0);
    const r = await t.cron(TEN_AM);
    expect(r.sent).toEqual([]);
    expect(t.pushes).toHaveLength(1);
    expect(r.report?.message).toContain("Site is down");
    expect(r.report?.message).toContain("KSP blocked the scraper");
    expect(r.report?.message).toContain("Check warning: Ledgers point at live data");
    await t.cron("2026-11-12T08:30:00Z");
    expect(t.pushes).toHaveLength(1);
  });

  it("sends one report-unavailable message when the status asset is missing", async () => {
    const t = setup(null);
    const r = await t.cron(TEN_AM);
    expect(r.report?.message).toContain("Ops report missing on the site");
    expect(t.pushes).toHaveLength(1);
    expect(t.pings).toEqual(["2026-11-12"]);
    await t.cron("2026-11-12T08:30:00Z");
    expect(t.pushes).toHaveLength(1);
  });

  it("retries an undelivered daily report without marking it sent or pinging", async () => {
    const t = setup();
    const failing = (async (input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === "https://ntfy.sh/"
        ? new Response("unavailable", { status: 503 })
        : t.fetcher(input, init)) as typeof fetch;
    expect((await runCron(t.env, new Date(TEN_AM), failing)).report).toBeNull();
    expect(t.db.meta.has("daily_report")).toBe(false);
    expect(t.pings).toEqual([]);
    await t.cron("2026-11-12T08:30:00Z");
    expect(t.pushes).toHaveLength(1);
    expect(t.pings).toEqual(["2026-11-12"]);
  });

  it("keeps retrying a rejected report through the day, then stops once delivered", async () => {
    const t = setup();
    // ntfy's free tier counts anonymous publishes per visitor IP; Workers share
    // egress IPs, so a 429 (code 42908) can last for hours.
    const rejected = (async (input: RequestInfo | URL, init?: RequestInit) =>
      String(input) === "https://ntfy.sh/"
        ? new Response('{"code":42908,"error":"daily message quota reached"}', {
            status: 429,
            headers: { "retry-after": "21600" },
          })
        : t.fetcher(input, init)) as typeof fetch;

    for (const at of ["2026-11-12T08:00:00Z", "2026-11-12T10:00:00Z", "2026-11-12T15:00:00Z"]) {
      expect((await runCron(t.env, new Date(at), rejected)).report).toBeNull();
    }
    expect(t.db.meta.has("daily_report")).toBe(false);
    expect(t.pings).toEqual([]);

    // 22:30 Israel: the quota freed up, so the report still arrives today.
    const late = await t.cron("2026-11-12T20:30:00Z");
    expect(late.report).not.toBeNull();
    expect(t.pushes).toHaveLength(1);
    expect(t.pings).toEqual(["2026-11-12"]);
    await t.cron("2026-11-12T21:00:00Z");
    expect(t.pushes).toHaveLength(1);
  });
});

describe("ops cron: alerts", () => {
  const missingIvory = () =>
    healthyStatus({ ivory: [crawl("ivory", "2026-11-09T02:10:00+00:00", { keys: 620 })] });

  it("tracks opening, persistence and resolution silently, even after 24h", async () => {
    const t = setup(missingIvory());
    await t.cron("2026-11-12T07:00:00Z"); // 09:00 Israel
    const openedAt = t.db.alerts.get("missing:ivory")!.opened_at;
    expect(t.db.alerts.get("missing:ivory")!.last_push).toBeNull();
    expect(t.pushes).toHaveLength(0);

    await t.cron("2026-11-12T07:30:00Z");
    expect(t.pushes).toHaveLength(0);

    await t.cron("2026-11-13T07:00:00Z");
    expect(t.pushes).toHaveLength(0);
    expect(t.db.alerts.get("missing:ivory")!.opened_at).toBe(openedAt);
    // An alert previously pushed by the old policy also resolves silently.
    t.db.alerts.get("missing:ivory")!.last_push = "2026-11-11T07:00:00Z";

    expect(t.db.alerts.get("missing:ivory")!.closed_at).toBeNull();
    // Ivory scraped again; the report was rebuilt today.
    const fresh = healthyStatus({
      ivory: [crawl("ivory", "2026-11-14T02:10:00+00:00", { keys: 620 })],
      tms: [crawl("tms", "2026-11-13T21:40:00+00:00")],
    });
    fresh.generated_at = "2026-11-14T05:30:00+00:00";
    t.setStatus(fresh);
    await t.cron("2026-11-14T07:00:00Z");
    expect(t.pushes).toHaveLength(0);
    expect(t.db.alerts.get("missing:ivory")!.closed_at).not.toBeNull();
  });

  it("urgent findings stay silent both overnight and during the day", async () => {
    const t = setup(missingIvory(), { siteOk: false });
    await t.cron("2026-11-12T01:00:00Z"); // 03:00 Israel
    expect(t.pushes).toHaveLength(0);
    expect(t.db.alerts.get("site-down")!.severity).toBe("urgent");
    await t.cron("2026-11-12T05:30:00Z"); // 07:30 Israel
    expect(t.pushes).toHaveLength(0);
    expect(t.db.alerts.get("missing:ivory")!.closed_at).toBeNull();
  });

  it("an API flood is urgent", async () => {
    const t = setup();
    takeAbuseHits();
    for (let i = 0; i < 300; i++) recordAbuse();
    const r = await t.cron("2026-11-12T07:00:00Z"); // 09:00 Israel: no daily report due yet
    expect(r.findings).toContainEqual(
      expect.objectContaining({
        title: "API flood (possible attack)",
        severity: "urgent",
      })
    );
    expect(t.pushes).toHaveLength(0);
    expect(takeAbuseHits()).toBe(0);
  });

  it("a failed normalize is an alert naming the step; a GitHub outage is none", async () => {
    const failed = setup(healthyStatus(), {
      normalize: {
        conclusion: "failure",
        updated_at: "2026-11-12T06:41:00Z",
        failedStep: "AI-extraction verifier (offline, Oct 2026)",
      },
    });
    const r = await failed.cron("2026-11-12T07:00:00Z");
    const f = r.findings.find((x) => x.key === "normalize-failed");
    expect(f?.severity).toBe("high");
    expect(f?.detail).toContain('at "AI-extraction verifier (offline, Oct 2026)"');
    expect(f?.detail).toContain("https://github.com/run/7");
    expect(failed.db.alerts.get("normalize-failed")!.closed_at).toBeNull();
    expect(failed.pushes).toHaveLength(0);

    const down = setup(healthyStatus(), { normalize: "down" });
    expect((await down.cron("2026-11-12T07:00:00Z")).findings).toEqual([]);
  });

  it("a check warning updates in the console when escalated without pushing", async () => {
    const ledgers = (nights: number): OpsChecks => ({
      schema: 1,
      generated_at: "2026-11-12T05:28:00+00:00",
      night: "2026-11-12",
      suite: "publish",
      escalate_nights: 3,
      blocked: false,
      checks: [
        {
          name: "ledgers",
          level: "quality",
          title: "Ledgers point at live data",
          status: "warn",
          exit: 1,
          seconds: 1,
          since: "2026-11-10T05:28:00+00:00",
          nights,
          detail: "[fail] qa_dismissed keys with no case: 299 > budget 10",
        },
      ],
    });
    const t = setup();
    t.setChecks(ledgers(1));
    const first = await t.cron("2026-11-12T07:00:00Z");
    expect(first.findings.map((f) => `${f.severity}:${f.key}`)).toEqual(["warn:check:ledgers"]);
    expect(t.pushes).toHaveLength(0);
    const openedAt = t.db.alerts.get("check:ledgers")!.opened_at;

    // Escalation updates console severity, not phone delivery.
    t.setChecks(ledgers(3));
    const night = await t.cron("2026-11-13T22:00:00Z");
    expect(night.findings[0]).toMatchObject({ key: "check:ledgers", severity: "urgent" });
    expect(t.db.alerts.get("check:ledgers")!.severity).toBe("urgent");
    expect(t.db.alerts.get("check:ledgers")!.opened_at).toBe(openedAt);
    expect(t.pushes).toHaveLength(0);

    // Fixed: the alert resolves.
    t.setChecks({
      ...ledgers(0),
      checks: [{ ...ledgers(0).checks[0], status: "pass", since: null, detail: "" }],
    });
    await t.cron("2026-11-14T07:00:00Z");
    expect(t.db.alerts.get("check:ledgers")!.closed_at).not.toBeNull();
    expect(t.pushes).toHaveLength(0);
  });

  it("no status file on the site is itself an alert", async () => {
    const t = setup(null);
    const r = await t.cron("2026-11-12T12:00:00Z");
    expect(r.findings.map((f) => f.key)).toEqual(["report-missing"]);
    // Past 10:00 the daily message still goes out and says the data is missing.
    expect(r.report?.title).toContain("report unavailable");
    await t.cron("2026-11-12T12:30:00Z");
    expect(t.pushes).toHaveLength(1);
  });

  it("sends nothing without an ntfy topic, and refuses a non-https one", async () => {
    const t = setup(missingIvory());
    t.env.NTFY_TOPIC_URL = undefined;
    await t.cron("2026-11-12T07:00:00Z");
    expect(t.pushes).toHaveLength(0);
    expect(
      await push(
        { ...t.env, NTFY_TOPIC_URL: "http://ntfy.sh/x" },
        { title: "t", message: "m", priority: 3, tags: [], click: "/" },
        t.fetcher
      )
    ).toBe(false);
    expect(
      await push(
        { ...t.env, NTFY_TOPIC_URL: "https://ntfy.sh/a/b" },
        { title: "t", message: "m", priority: 3, tags: [], click: "/" },
        t.fetcher
      )
    ).toBe(false);
  });
});

describe("POST /api/ops/event", () => {
  const event = (body: unknown, token = "nano-secret-token") =>
    new Request("https://mifrat.example/api/ops/event", {
      method: "POST",
      headers: { authorization: `Bearer ${token}`, "content-type": "application/json" },
      body: JSON.stringify(body),
    });

  it("needs the bearer token", async () => {
    const t = setup();
    expect(
      (await handleEvent(event({ vendor: "tms", outcome: "ok" }, "wrong"), t.env, new Date()))
        .status
    ).toBe(401);
    expect(
      (await handleEvent(event({ vendor: "tms", outcome: "ok" }, ""), t.env, new Date())).status
    ).toBe(401);
    const noToken = { ...t.env, OPS_INGEST_TOKEN: undefined };
    expect(
      (await handleEvent(event({ vendor: "tms", outcome: "ok" }), noToken, new Date())).status
    ).toBe(401);
    expect(t.db.runs).toHaveLength(0);
  });

  it("validates vendor and outcome", async () => {
    const t = setup();
    expect(
      (await handleEvent(event({ vendor: "TMS!", outcome: "ok" }), t.env, new Date())).status
    ).toBe(400);
    expect(
      (await handleEvent(event({ vendor: "tms", outcome: "exploded" }), t.env, new Date())).status
    ).toBe(400);
    const big = event({ vendor: "tms", outcome: "failed", detail: "x".repeat(5000) });
    expect((await handleEvent(big, t.env, new Date())).status).toBe(413);
  });

  it("rejects wrong-shaped bodies instead of coercing them (2026-12-10 audit)", async () => {
    const t = setup();
    const at = new Date();
    // JSON null used to throw on body.vendor (unhandled 500).
    expect((await handleEvent(event(null), t.env, at)).status).toBe(400);
    expect((await handleEvent(event(["tms"]), t.env, at)).status).toBe(400);
    expect((await handleEvent(event({ vendor: ["tms"], outcome: "ok" }), t.env, at)).status).toBe(
      400
    );
    expect(
      (await handleEvent(event({ vendor: "tms", outcome: "ok", items: -5 }), t.env, at)).status
    ).toBe(400);
    expect(
      (await handleEvent(event({ vendor: "tms", outcome: "ok", items: "12" }), t.env, at)).status
    ).toBe(400);
    expect(
      (await handleEvent(event({ vendor: "tms", outcome: "ok", items: 12.9 }), t.env, at)).status
    ).toBe(201);
    expect(t.db.runs.at(-1)?.items).toBe(12);
    expect((await handleEvent(event({ vendor: "tms", outcome: "ok" }), t.env, at)).status).toBe(
      201
    );
    expect(t.db.runs.at(-1)?.items).toBeNull();
  });

  it("caps the event body by bytes, not characters, without buffering it whole", async () => {
    const t = setup();
    // ~850 chars but ~2,450 UTF-8 bytes: over the 2,048-byte cap on bytes alone.
    const payload = JSON.stringify({ vendor: "tms", outcome: "ok", detail: "₪".repeat(800) });
    expect(payload.length).toBeLessThan(2048);
    expect(new TextEncoder().encode(payload).length).toBeGreaterThan(2048);
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(payload));
        controller.close();
      },
    });
    const req = new Request("https://mifrat.example/api/ops/event", {
      method: "POST",
      headers: { authorization: "Bearer nano-secret-token", "content-type": "application/json" },
      body: stream,
      duplex: "half",
    } as RequestInit);
    expect(req.headers.get("content-length")).toBeNull();
    expect((await handleEvent(req, t.env, new Date())).status).toBe(413);
    expect(t.db.runs).toHaveLength(0);
  });

  it("records a block immediately without a separate phone message", async () => {
    const t = setup();
    const at = new Date("2026-11-12T01:00:00Z"); // 03:00 Israel
    const res = await handleEvent(
      event({ vendor: "ksp", outcome: "blocked", detail: "HTTP 403 cf-mitigated" }),
      t.env,
      at
    );
    expect(res.status).toBe(201);
    expect(t.db.runs[0]).toMatchObject({ vendor: "ksp", ok: 0, outcome: "blocked" });
    expect(t.pushes).toHaveLength(0);
    expect(t.db.alerts.get("blocked:ksp")!.title).toBe("KSP blocked the scraper");
    // The next cron keeps the finding open without pushing.
    await runCron(t.env, new Date("2026-11-12T01:30:00Z"), t.fetcher);
    expect(t.pushes).toHaveLength(0);
  });
  it("records phase events without resolving unrelated alerts", async () => {
    const t = setup();
    t.db.alerts.set("site-down", {
      key: "site-down",
      severity: "urgent",
      title: "Site is down",
      detail: "",
      opened_at: "2026-11-12T00:00:00Z",
      last_push: null,
      closed_at: null,
    });
    const at = new Date("2026-11-12T01:00:00Z");
    expect(
      (await handleEvent(event({ vendor: "ksp_eilat", outcome: "blocked" }), t.env, at)).status
    ).toBe(201);
    expect(t.db.alerts.get("site-down")!.closed_at).toBeNull();
    expect(t.db.runs[0]).toMatchObject({ vendor: "ksp_eilat", ok: 0 });
    expect(t.db.alerts.get("blocked:ksp_eilat")!.title).toBe("KSP Eilat blocked the scraper");
    expect(t.pushes).toHaveLength(0);
    expect(
      (await handleEvent(event({ vendor: "ksp_detail", outcome: "failed" }), t.env, at)).status
    ).toBe(201);
    expect((await handleEvent(event({ vendor: "madeup", outcome: "ok" }), t.env, at)).status).toBe(
      400
    );
  });
});

describe("admin password", () => {
  let ipSeq = 0;
  const basic = (password: string) => `Basic ${btoa(`admin:${password}`)}`;
  const req = (path: string, auth?: string, ip = `198.51.100.${++ipSeq}`) =>
    new Request(`https://x${path}`, {
      headers: { "cf-connecting-ip": ip, ...(auth ? { authorization: auth } : {}) },
    });
  const withPassword = () => {
    const t = setup();
    t.env.ADMIN_PASSWORD = "correct horse battery";
    return t;
  };

  it("is locked (403) when no ADMIN_PASSWORD is set", async () => {
    const t = setup();
    expect(
      (await handleAdmin("/api/admin/runs", req("/api/admin/runs", basic("x")), t.env)).status
    ).toBe(403);
    const page = await handleAdminPage(req("/admin/"), new URL("https://x/admin/"), t.env);
    expect(page.status).toBe(403);
  });

  it("asks for the password (401 + Basic challenge), then serves", async () => {
    const t = withPassword();
    const none = await handleAdmin("/api/admin/runs", req("/api/admin/runs"), t.env);
    expect(none.status).toBe(401);
    expect(none.headers.get("www-authenticate")).toContain("Basic");
    expect(
      (await handleAdmin("/api/admin/runs", req("/api/admin/runs", basic("wrong")), t.env)).status
    ).toBe(401);
    expect(
      (
        await handleAdmin(
          "/api/admin/runs",
          req("/api/admin/runs", basic("correct horse battery")),
          t.env
        )
      ).status
    ).toBe(200);
    expect(
      (
        await handleAdmin(
          "/api/admin/alerts",
          req("/api/admin/alerts", basic("correct horse battery")),
          t.env
        )
      ).status
    ).toBe(200);
    expect(
      (
        await handleAdmin(
          "/api/admin/nope",
          req("/api/admin/nope", basic("correct horse battery")),
          t.env
        )
      ).status
    ).toBe(404);
  });

  it("serves only the page and its data files", async () => {
    const t = withPassword();
    t.setChecks({
      schema: 1,
      generated_at: "x",
      night: "x",
      suite: "publish",
      escalate_nights: 3,
      blocked: false,
      checks: [],
    });
    const ok = basic("correct horse battery");
    const page = (p: string) => handleAdminPage(req(p, ok), new URL(`https://x${p}`), t.env);
    expect((await page("/admin/data/status.json")).status).toBe(200);
    expect((await page("/admin/data/checks.json")).status).toBe(200);
    expect(
      (
        await handleAdminPage(
          req("/admin/data/checks.json"),
          new URL("https://x/admin/data/checks.json"),
          t.env
        )
      ).status
    ).toBe(401);
    expect((await page("/admin/data/status.json")).headers.get("cache-control")).toBe(
      "private, no-store"
    );
    expect((await page("/admin/data/memory.json")).status).toBe(404);
    expect((await page("/admin/../wrangler.jsonc")).status).toBe(404);
    expect(
      (
        await handleAdminPage(
          req("/admin/data/status.json"),
          new URL("https://x/admin/data/status.json"),
          t.env
        )
      ).status
    ).toBe(401);
  });

  it.each([
    ["/admin/data/qa.json", "/admin/data/qa.private.json"],
    ["/admin/data/spec_report.json", "/admin/data/spec_report.private.json"],
  ])("guards %s and still refuses %s", async (allowed, unknown) => {
    const t = withPassword();
    const ok = basic("correct horse battery");
    const missing = await handleAdminPage(req(allowed), new URL(`https://x${allowed}`), t.env);
    expect(missing.status).toBe(401);
    const locked = setup();
    const noConfig = await handleAdminPage(
      req(allowed),
      new URL(`https://x${allowed}`),
      locked.env
    );
    expect(noConfig.status).toBe(403);
    const res = await handleAdminPage(req(allowed, ok), new URL(`https://x${allowed}`), t.env);
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    const refused = await handleAdminPage(req(unknown, ok), new URL(`https://x${unknown}`), t.env);
    expect(refused.status).toBe(404);
  });

  it("rate-limits a whole IPv6 /64, not just one address (2026-12-10 audit)", async () => {
    const t = withPassword();
    const wrong = async (ip: string) =>
      (await adminAuth(req("/api/admin/runs", basic("nope"), ip), t.env))?.status;
    for (let i = 1; i <= 10; i++) {
      expect(await wrong(`2001:db8:abcd:12::${i}`)).toBe(401);
    }
    // One more host inside the same /64 is locked out; a neighbouring /64 is not.
    expect(await wrong("2001:db8:abcd:12::99")).toBe(429);
    expect(await wrong("2001:db8:abcd:13::1")).toBe(401);
  });

  it("a flood of headerless requests cannot wipe the failure counters", async () => {
    const t = withPassword();
    const target = "203.0.113.200";
    const wrong = async () =>
      (await adminAuth(req("/api/admin/runs", basic("nope"), target), t.env))?.status;
    for (let i = 0; i < 9; i++) expect(await wrong()).toBe(401);
    for (let i = 0; i < 5002; i++) {
      const ip = `198.18.${(i >> 8) & 255}.${i & 255}`;
      expect((await adminAuth(req("/api/admin/runs", undefined, ip), t.env))?.status).toBe(401);
    }
    expect(await wrong()).toBe(401); // 10th failure, still counted
    expect(await wrong()).toBe(429); // locked now
  });

  it("accepts a non-ASCII password sent as UTF-8 Basic credentials", async () => {
    const t = withPassword();
    t.env.ADMIN_PASSWORD = "pässwörd";
    const utf8Basic = `Basic ${btoa(
      String.fromCharCode(...new TextEncoder().encode("admin:pässwörd"))
    )}`;
    expect(await adminAuth(req("/api/admin/runs", utf8Basic), t.env)).toBeNull();
  });

  it("counts parallel wrong passwords, and sends workers.dev to the main address", async () => {
    const t = withPassword();
    const codes = await Promise.all(
      Array.from({ length: 30 }, async () => {
        const res = await adminAuth(req("/admin/", basic("nope"), "203.0.113.78"), t.env);
        return res?.status;
      })
    );
    expect(codes.filter((c) => c === 401)).toHaveLength(10);
    const other = new Request("https://mifrat.avizi.workers.dev/admin/", {
      headers: { authorization: basic("correct horse battery") },
    });
    const moved = await adminAuth(other, t.env);
    expect(moved?.status).toBe(302);
    expect(moved?.headers.get("location")).toBe("https://mifrat.me/admin/");
  });

  it("Rebuild report dispatches ops-report.yml once per 5 minutes", async () => {
    const t = withPassword();
    resetRebuildCooldown();
    const calls: { url: string; init?: RequestInit }[] = [];
    const gh = (async (url: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(url), init });
      return new Response(null, { status: 204 });
    }) as typeof fetch;
    const post = (headers: Record<string, string> = {}) =>
      new Request("https://x/api/admin/rebuild", {
        method: "POST",
        headers: {
          "cf-connecting-ip": `198.51.100.${++ipSeq}`,
          authorization: basic("correct horse battery"),
          ...headers,
        },
      });
    // No token configured: a clear 501, nothing sent.
    expect((await handleAdmin("/api/admin/rebuild", post(), t.env, gh)).status).toBe(501);
    t.env.GH_DISPATCH_TOKEN = "github_pat_test";
    // Cross-site POST refused before anything is sent.
    expect(
      (await handleAdmin("/api/admin/rebuild", post({ "sec-fetch-site": "cross-site" }), t.env, gh))
        .status
    ).toBe(403);
    expect(calls).toHaveLength(0);
    const ok = await handleAdmin(
      "/api/admin/rebuild",
      post({ "sec-fetch-site": "same-origin" }),
      t.env,
      gh
    );
    expect(ok.status).toBe(202);
    expect(calls[0].url).toBe(
      "https://api.github.com/repos/Av1zi/Mifrat/actions/workflows/ops-report.yml/dispatches"
    );
    expect(new Headers(calls[0].init?.headers).get("authorization")).toBe("Bearer github_pat_test");
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({ ref: "main" });
    expect((await handleAdmin("/api/admin/rebuild", post(), t.env, gh)).status).toBe(429);
    expect(calls).toHaveLength(1);
    // Needs the password and POST.
    resetRebuildCooldown();
    const noAuth = new Request("https://x/api/admin/rebuild", {
      method: "POST",
      headers: { "cf-connecting-ip": "198.51.100.250" },
    });
    expect((await handleAdmin("/api/admin/rebuild", noAuth, t.env, gh)).status).toBe(401);
    expect(
      (
        await handleAdmin(
          "/api/admin/rebuild",
          req("/api/admin/rebuild", basic("correct horse battery")),
          t.env,
          gh
        )
      ).status
    ).toBe(405);
    expect(calls).toHaveLength(1);
  });

  it("reports a GitHub refusal instead of pretending", async () => {
    const t = withPassword();
    t.env.GH_DISPATCH_TOKEN = "github_pat_test";
    resetRebuildCooldown();
    const gh = (async () => new Response("{}", { status: 403 })) as unknown as typeof fetch;
    const res = await handleAdmin(
      "/api/admin/rebuild",
      new Request("https://x/api/admin/rebuild", {
        method: "POST",
        headers: {
          "cf-connecting-ip": "198.51.100.251",
          authorization: basic("correct horse battery"),
        },
      }),
      t.env,
      gh
    );
    expect(res.status).toBe(502);
    expect(((await res.json()) as { error: string }).error).toContain("HTTP 403");
  });

  it("locks an IP out after 10 wrong passwords", async () => {
    const t = withPassword();
    const ip = "203.0.113.77";
    for (let i = 0; i < 10; i++) {
      expect(
        (
          await handleAdmin(
            "/api/admin/runs",
            req("/api/admin/runs", basic(`guess${i}`), ip),
            t.env
          )
        ).status
      ).toBe(401);
    }
    const locked = await handleAdmin(
      "/api/admin/runs",
      req("/api/admin/runs", basic("correct horse battery"), ip),
      t.env
    );
    expect(locked.status).toBe(429);
  });

  it("routes /admin/ and /api/admin/* through the Worker with security headers", async () => {
    const t = withPassword();
    const env = { ...t.env, LISTS_DB: t.db } as Parameters<typeof worker.fetch>[1];
    for (const p of ["/admin/", "/admin", "/admin/data/changes.json", "/api/admin/runs"]) {
      const res = await worker.fetch(req(p), env, { waitUntil() {} });
      expect(res.status).toBe(401);
      expect(res.headers.get("x-frame-options")).toBe("DENY");
    }
  });
});
