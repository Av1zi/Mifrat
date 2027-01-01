import { readFileSync } from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import {
  activityStats,
  countActivity,
  liveNow,
  MAX_VIEWS_PER_DAY,
  parseActivity,
  pruneActivity,
} from "../activity-worker";
import { ACTIVITY_KEY, createTracker, weekStart, type ActivityReport } from "../src/activity";
import {
  average,
  axisTop,
  daySeries,
  mergeFirstWeek,
  metricsView,
  rankParts,
  weeklyAverage,
  type MetricsData,
} from "../src/admin/metrics";
import type { StatsDb } from "../stats-worker";
import worker from "../worker";

type Env = Parameters<typeof worker.fetch>[1];

/** Real SQLite behind the D1 calls, with the real migrations applied. */
function database() {
  const sqlite = new DatabaseSync(":memory:");
  for (const file of ["0001_lists.sql", "0002_ops.sql"]) {
    sqlite.exec(readFileSync(path.resolve(import.meta.dirname, "../migrations", file), "utf8"));
  }
  const db: StatsDb = {
    prepare(query) {
      const stmt = sqlite.prepare(query);
      let args: (string | number)[] = [];
      const bound = {
        bind(...values: unknown[]) {
          args = values as (string | number)[];
          return bound;
        },
        first: async <T>() => (stmt.get(...args) ?? null) as T | null,
        run: async () => stmt.run(...args),
        all: async <T>() => ({ results: stmt.all(...args) as T[] }),
      };
      return bound;
    },
  };
  sqlite
    .prepare("INSERT INTO lists (id, build, build_hash) VALUES ('abc123', ?, 'h')")
    .run(JSON.stringify({ cpu: ["cpu:a"] }));
  const names = () =>
    sqlite
      .prepare("SELECT name FROM ops_meta ORDER BY name")
      .all()
      .map((r) => r.name);
  return { sqlite, db, names };
}

const NOW = new Date("2026-12-30T18:07:00Z"); // a Wednesday
const report = (extra: Partial<ActivityReport> = {}): ActivityReport => ({
  live: true,
  week: false,
  parts: [],
  builds: [],
  ...extra,
});
const minutes = (n: number) => new Date(NOW.getTime() + n * 60_000);

describe("activity counts", () => {
  it("adds up browsers, weeks, parts and real build links", async () => {
    const { db } = database();
    await countActivity(db, report({ week: true, parts: ["cpu:a", "gpu:b"] }), NOW);
    await countActivity(db, report({ parts: ["cpu:a"], builds: ["abc123", "zzz999"] }), NOW);
    await countActivity(db, report({ live: false, builds: ["abc123"] }), NOW);
    const stats = await activityStats(db, NOW);
    expect(stats.now).toBe(2);
    expect(stats.live).toEqual([{ at: "2026-12-30T18:05:00.000Z", browsers: 2 }]);
    expect(stats.weeks).toEqual([{ period: "2026-12-27", visitors: 1 }]);
    expect(stats.week.parts).toEqual([
      { id: "cpu:a", views: 2 },
      { id: "gpu:b", views: 1 },
    ]);
    // zzz999 is not a stored link, so it was never counted.
    expect(stats.week.builds).toEqual([{ id: "abc123", views: 2, build: { cpu: ["cpu:a"] } }]);
    expect(stats.capped).toBe(false);
  });

  it("keeps the last full window while the new one fills, then drops to zero", async () => {
    const { db } = database();
    await countActivity(db, report(), NOW);
    await countActivity(db, report(), NOW);
    await countActivity(db, report(), minutes(4));
    expect(await liveNow(db, minutes(4))).toBe(2);
    expect(await liveNow(db, minutes(20))).toBe(0);
  });

  it("separates the 7-day list from the 30-day one", async () => {
    const { db } = database();
    await countActivity(db, report({ parts: ["old"] }), minutes(-10 * 24 * 60));
    const stats = await activityStats(db, NOW);
    expect(stats.week.parts).toEqual([]);
    expect(stats.month.parts).toEqual([{ id: "old", views: 1 }]);
  });

  it("stops writing views past the daily limit, and says so", async () => {
    const { sqlite, db, names } = database();
    sqlite
      .prepare("INSERT INTO ops_meta VALUES ('views:2026-12-30:t:', ?)")
      .run(String(MAX_VIEWS_PER_DAY));
    await countActivity(db, report({ parts: ["cpu:a"] }), NOW);
    expect(names()).toEqual(["live:2026-12-30T18:05", "views:2026-12-30:t:"]);
    expect((await activityStats(db, NOW)).capped).toBe(true);
    const total = () =>
      sqlite.prepare("SELECT value FROM ops_meta WHERE name LIKE 'views:%'").get();
    const before = total();
    await countActivity(db, report({ live: false, parts: ["cpu:a"] }), NOW);
    expect(total()).toEqual(before);
  });

  it("deletes old rows and nothing else", async () => {
    const { sqlite, db, names } = database();
    const keep = [
      "daily_report",
      "live:2026-12-29T10:00",
      "views:2026-12-01:p:x",
      "visitors:day:2026-01-01",
      "week:2026-01-04",
    ];
    for (const name of [...keep, "live:2026-12-27T10:00", "views:2026-09-01:p:x"]) {
      sqlite.prepare("INSERT INTO ops_meta VALUES (?, '1')").run(name);
    }
    await pruneActivity(db, NOW);
    expect(names()).toEqual(keep);
  });

  it("rejects anything but the expected fields", () => {
    expect(parseActivity(report({ parts: ["a", "a"] }))).toEqual(report({ parts: ["a"] }));
    const eleven = Array.from({ length: 11 }, (_, i) => `p${i}`);
    for (const bad of [
      null,
      [],
      {},
      { ...report(), live: 1 },
      report({ parts: ["a b"] }),
      report({ parts: ["x".repeat(201)] }),
      report({ parts: eleven }),
      report({ builds: ["../x"] }),
    ]) {
      expect(parseActivity(bad)).toBeNull();
    }
  });

  it("stores no address or browser details, and keeps the totals behind the password", async () => {
    const { sqlite, db } = database();
    const env = { LISTS_DB: db, ASSETS: { fetch }, ADMIN_PASSWORD: "pw" } as unknown as Env;
    const ctx = { waitUntil() {} };
    const send = (headers: Record<string, string> = {}) =>
      worker.fetch(
        new Request("https://mifrat.me/api/activity", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "cf-connecting-ip": "203.0.113.77",
            "user-agent": "secret-agent",
            ...headers,
          },
          body: JSON.stringify(report({ parts: ["cpu:a"] })),
        }),
        env,
        ctx
      );
    expect((await send()).status).toBe(204);
    expect((await send({ origin: "https://evil.example" })).status).toBe(403);
    const rows = JSON.stringify(sqlite.prepare("SELECT * FROM ops_meta").all());
    expect(rows).toContain("cpu:a");
    expect(rows).not.toMatch(/203\.0|secret-agent/);
    const admin = (headers: Record<string, string>) =>
      worker.fetch(new Request("https://mifrat.me/api/admin/activity", { headers }), env, ctx);
    expect((await admin({})).status).toBe(401);
    const allowed = await admin({ authorization: `Basic ${btoa("ziv:pw")}` });
    expect(((await allowed.json()) as { week: unknown }).week).toMatchObject({
      parts: [{ id: "cpu:a", views: 1 }],
    });
  });
});

describe("activity in the browser", () => {
  function browser(status = 204) {
    const data = new Map<string, string>();
    const sent: ActivityReport[] = [];
    const env = { at: NOW, status, retryAfter: "" };
    const open = () =>
      createTracker({
        storage: {
          getItem: (k) => data.get(k) ?? null,
          setItem: (k, v) => void data.set(k, v),
          removeItem: (k) => void data.delete(k),
        },
        fetch: (async (_url, init) => {
          sent.push(JSON.parse(String(init?.body)));
          return new Response(null, {
            status: env.status,
            headers: env.retryAfter ? { "retry-after": env.retryAfter } : {},
          });
        }) as typeof fetch,
        now: () => env.at,
      });
    return { data, sent, env, open };
  }

  it("reports once per 5 minutes, and sends waiting views when the page is left", async () => {
    const b = browser();
    const page = b.open();
    page.view("p", "cpu:a");
    await page.report(false);
    await page.report(false);
    page.view("p", "cpu:a"); // already counted today
    page.view("b", "abc123");
    await page.report(false);
    expect(b.sent).toEqual([report({ week: true, parts: ["cpu:a"] })]);
    await page.report(true);
    await page.report(true);
    expect(b.sent.slice(1)).toEqual([report({ live: false, builds: ["abc123"] })]);
    b.env.at = minutes(5);
    await page.report(false);
    expect(b.sent[2]).toEqual(report());
  });

  it("counts a part again the next day, and a week once", async () => {
    const b = browser();
    for (const day of [0, 1, 4]) {
      b.env.at = minutes(day * 24 * 60);
      const page = b.open();
      page.view("p", "cpu:a");
      await page.report(false);
    }
    // Wednesday, Thursday, then Sunday of the next week.
    expect(b.sent.map((r) => r.week)).toEqual([true, false, true]);
    expect(b.sent.every((r) => r.parts.length === 1)).toBe(true);
  });

  it("tries again after a failure", async () => {
    const b = browser(500);
    const page = b.open();
    page.view("p", "cpu:a");
    await page.report(false);
    expect(b.data.has(ACTIVITY_KEY)).toBe(false);
    b.env.status = 204;
    b.env.at = minutes(5);
    await page.report(false);
    expect(b.sent[1]).toEqual(b.sent[0]);
  });

  it("waits longer after each failure, and as long as the server asks", async () => {
    const b = browser(503);
    const page = b.open();
    page.view("p", "cpu:a");
    const sentBy = async (minute: number) => {
      b.env.at = minutes(minute);
      await page.report(false);
      await page.report(true);
      return b.sent.length;
    };
    expect(await sentBy(0)).toBe(1);
    expect(await sentBy(4)).toBe(1);
    expect(await sentBy(5)).toBe(2);
    expect(await sentBy(14)).toBe(2);
    b.env.retryAfter = "7200";
    expect(await sentBy(15)).toBe(3);
    expect(await sentBy(134)).toBe(3);
    b.env.status = 204;
    expect(await sentBy(135)).toBe(4);
    expect(b.sent[3].parts).toEqual(["cpu:a"]);
    expect(await sentBy(140)).toBe(5);
  });
});

describe("metrics tab", () => {
  const days = [
    { period: "2026-12-30", visitors: 1, fresh: 0 },
    { period: "2026-12-29", visitors: 10, fresh: 4 },
    { period: "2026-12-27", visitors: 20, fresh: 20 },
  ];

  it("counts a missing day as zero, but not the days before counting began", () => {
    const series = daySeries(days, "2026-12-29", 4);
    expect(series.map((p) => p.visitors)).toEqual([null, 20, 0, 10]);
    expect(average(series)).toBe(10);
    expect(average([])).toBeNull();
  });

  it("averages full weeks only", () => {
    const weeks = [
      { period: "2026-12-27", visitors: 5 },
      { period: "2026-12-20", visitors: 40 },
      { period: "2026-12-13", visitors: 60 },
      { period: "2026-12-06", visitors: 3 },
    ];
    expect(weekStart("2026-12-30")).toBe("2026-12-27");
    expect(weeklyAverage(weeks, "2026-12-30")).toBe(50);
    expect(weeklyAverage(weeks.slice(0, 1), "2026-12-30")).toBeNull();
  });

  it("replaces the first week's short count with its real total", () => {
    const first = { period: "2026-12-27", visitors: 22 };
    const next = { period: "2027-01-03", visitors: 30 };
    expect(mergeFirstWeek([next, { ...first, visitors: 11 }], first)).toEqual([next, first]);
    expect(mergeFirstWeek([], first)).toEqual([first]);
    expect(mergeFirstWeek([next], null)).toEqual([next]);
  });

  it("splits a day into new and returning devices, and offers to leave this browser out", () => {
    const markup = metricsView(data, NOW, 7).value;
    expect(markup).toContain("10 visitors, Returning 6, New 4");
    expect(markup).toContain("Don&#39;t count this browser");
    expect(metricsView({ ...data, ignored: true }, NOW, 7).value).toContain(
      "This browser is not counted."
    );
  });

  it("rounds the axis up", () => {
    expect([0, 4, 7, 13, 101].map(axisTop)).toEqual([4, 4, 8, 20, 150]);
  });

  const data: MetricsData = {
    visitors: { days, months: [], all: 24, firstWeek: null },
    activity: {
      now: 3,
      live: [],
      weeks: [],
      capped: false,
      week: {
        parts: [
          { id: "gone", views: 9 },
          { id: "a", views: 2 },
          { id: "a-old", views: 1 },
        ],
        builds: [{ id: "abc123", views: 4, build: { cpu: ["a-old"], psu: ["gone"] } }],
      },
      month: { parts: [], builds: [] },
    },
    index: [["a", "cpu", 700, "AMD", "Ryzen <5>"]],
    aliases: { "a-old": "a" },
  };

  it("folds retired ids together and drops parts that left the catalog", () => {
    expect(rankParts(data.activity!.week.parts, data)).toEqual([{ row: data.index![0], views: 3 }]);
  });

  it("shows the live number, the averages, parts and builds, escaped", () => {
    const markup = metricsView(data, NOW, 7).value;
    expect(markup).toContain('id="live-now">3<');
    expect(markup).toContain('href="/list/abc123"');
    expect(markup).toContain("Ryzen &lt;5&gt;");
    expect(markup).toContain("1 without a price");
    expect(metricsView(data, NOW, 30).value).toContain("No part views counted in this period yet.");
    expect(metricsView({ ...data, visitors: null, activity: null }, NOW, 7).value).toContain(
      "Not available here"
    );
  });
});
