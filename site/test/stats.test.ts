import { readFileSync } from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import { mergeAliases, POPULAR_ENABLED } from "../src/popular";
import { countVisit as countBrowser, isTestBrowser, VISIT_KEY } from "../src/visit";
import {
  countVisit,
  parseVisit,
  POPULAR_SINCE,
  popularParts,
  visitorStats,
  type StatsDb,
} from "../stats-worker";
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
  let seq = 0;
  const share = (build: Record<string, string[]>, at = POPULAR_SINCE) => {
    seq++;
    sqlite
      .prepare("INSERT INTO lists (id, build, build_hash, created_at) VALUES (?, ?, ?, ?)")
      .run(`id${seq}`, JSON.stringify(build), `hash${seq}`, at);
  };
  return { sqlite, db, share };
}

const NOW = new Date("2026-12-31T23:30:00Z"); // already January 1 in Israel

describe("visitor count", () => {
  it("adds to the day, and to the month and total only when the browser says so", async () => {
    const { db } = database();
    await countVisit(db, { month: true, first: true }, NOW);
    await countVisit(db, { month: true, first: false }, NOW);
    await countVisit(db, { month: false, first: false }, NOW);
    expect(await visitorStats(db)).toEqual({
      days: [{ period: "2027-01-01", visitors: 3, fresh: 1 }],
      months: [{ period: "2027-01", visitors: 2 }],
      all: 1,
      firstWeek: { period: "2026-12-27", visitors: 1 },
    });
  });

  it("writes one row per visit and adds the counts from before 2026-12-31", async () => {
    const { sqlite, db } = database();
    const old = sqlite.prepare("INSERT INTO ops_meta (name, value) VALUES (?, ?)");
    old.run("visitors:day:2026-12-30", "7");
    old.run("visitors:day:2027-01-01", "1");
    old.run("visitors:month:2026-12", "6");
    old.run("visitors:all", "5");
    old.run("daily_report", "2026-12-30");
    await countVisit(db, { month: true, first: true }, NOW);
    expect(
      sqlite.prepare("SELECT value FROM ops_meta WHERE name = 'visitors:2027-01-01'").get()
    ).toEqual({
      value: '{"day":1,"month":1,"first":1}',
    });
    expect(sqlite.prepare("SELECT COUNT(*) AS n FROM ops_meta").get()).toEqual({ n: 6 });
    expect(await visitorStats(db)).toEqual({
      days: [
        { period: "2027-01-01", visitors: 2, fresh: 1 },
        { period: "2026-12-30", visitors: 7, fresh: 5 },
      ],
      months: [
        { period: "2027-01", visitors: 1 },
        { period: "2026-12", visitors: 6 },
      ],
      all: 6,
      firstWeek: { period: "2026-12-27", visitors: 6 },
    });
  });

  it("works out new visitors for the days before they were stored", async () => {
    const { sqlite, db } = database();
    const old = sqlite.prepare("INSERT INTO ops_meta (name, value) VALUES (?, ?)");
    old.run("visitors:day:2026-12-29", "3");
    old.run("visitors:day:2026-12-30", "9");
    old.run("visitors:all", "10");
    old.run("visitors:2026-12-30", '{"day":4,"month":3,"first":2}');
    old.run("visitors:2027-01-03", '{"day":5,"month":5,"first":4}');
    const stats = await visitorStats(db);
    expect(stats.days).toEqual([
      { period: "2027-01-03", visitors: 5, fresh: 4 },
      { period: "2026-12-30", visitors: 13, fresh: 9 },
      { period: "2026-12-29", visitors: 3, fresh: 3 },
    ]);
    expect(stats.all).toBe(16);
    expect(stats.firstWeek).toEqual({ period: "2026-12-27", visitors: 12 });
  });

  it("accepts only the two flags", () => {
    expect(parseVisit({ month: true, first: false })).toEqual({ month: true, first: false });
    for (const bad of [null, [], {}, { month: 1, first: true }, "x"]) {
      expect(parseVisit(bad)).toBeNull();
    }
  });

  it("stores totals only, whatever the request carries", async () => {
    const { sqlite, db } = database();
    const env = { LISTS_DB: db, ASSETS: { fetch } } as unknown as Env;
    const send = (origin: string, headers: Record<string, string> = {}) =>
      worker.fetch(
        new Request(`${origin}/api/visit`, {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "cf-connecting-ip": "203.0.113.9",
            "user-agent": "secret-agent",
            ...headers,
          },
          body: JSON.stringify({ month: true, first: true }),
        }),
        env,
        { waitUntil() {} }
      );
    expect((await send("https://mifrat.me")).status).toBe(204);
    expect((await send("https://mifrat.me", { "sec-fetch-site": "cross-site" })).status).toBe(403);
    // The workers.dev copy of the site is not counted.
    expect((await send("https://mifrat.avizi.workers.dev")).status).toBe(204);
    const rows = sqlite.prepare("SELECT name, value FROM ops_meta ORDER BY name").all();
    expect(rows).toHaveLength(1);
    expect(rows[0].value).toBe('{"day":1,"month":1,"first":1}');
    expect(JSON.stringify(rows)).not.toMatch(/203\.0|secret-agent/);
  });
});

describe("counting in the browser", () => {
  it("knows the browsers Claude checks the site with", () => {
    const chrome =
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/143.0.0.0 Safari/537.36";
    expect(isTestBrowser(chrome)).toBe(false);
    expect(isTestBrowser(chrome.replace("Chrome/", "Claude/1.2 Chrome/"))).toBe(true);
    expect(isTestBrowser(`${chrome} Electron/39.1.0`)).toBe(true);
    expect(isTestBrowser(chrome.replace("Chrome/", "HeadlessChrome/"))).toBe(true);
    expect(isTestBrowser(`${chrome} (compatible; Googlebot/2.1)`)).toBe(true);
  });

  function browser(stored: string | null, status = 204) {
    const data = new Map(stored === null ? [] : [[VISIT_KEY, stored]]);
    const sent: unknown[] = [];
    const run = (skip = false) =>
      countBrowser({
        storage: {
          getItem: (k) => data.get(k) ?? null,
          setItem: (k, v) => void data.set(k, v),
          removeItem: (k) => void data.delete(k),
        },
        fetch: (async (_url, init) => {
          sent.push(JSON.parse(String(init?.body)));
          return new Response(null, { status });
        }) as typeof fetch,
        skip,
        now: NOW,
      });
    return { data, sent, run };
  }

  it("counts a new browser once a day", async () => {
    const b = browser(null);
    await b.run();
    await b.run();
    expect(b.sent).toEqual([{ month: true, first: true }]);
    expect(b.data.get(VISIT_KEY)).toBe("2027-01-01");
  });

  it("knows a returning browser from a new one", async () => {
    const newMonth = browser("2026-12-31");
    await newMonth.run();
    expect(newMonth.sent).toEqual([{ month: true, first: false }]);
  });

  it("tries again after a failure", async () => {
    const fresh = browser(null, 500);
    await fresh.run();
    expect(fresh.data.has(VISIT_KEY)).toBe(false);
    const known = browser("2026-12-30", 500);
    await known.run();
    expect(known.data.get(VISIT_KEY)).toBe("2026-12-30");
  });

  it("sends and stores nothing when the visitor opted out", async () => {
    const b = browser(null);
    await b.run(true);
    expect(b.sent).toEqual([]);
    expect(b.data.size).toBe(0);
  });
});

describe("popular parts", () => {
  it("counts builds, not copies, and hides parts seen in one build", async () => {
    const { db, share } = database();
    share({ cpu: ["a"], memory: ["m", "m"] });
    share({ cpu: ["a"], memory: ["m"] });
    share({ cpu: ["b"] });
    share({ cpu: ["a"], extras: ["x"] });
    share({ cpu: ["b"], extras: ["x"] });
    share({ cpu: ["c"] });
    const { slots } = await popularParts(db);
    expect(slots.cpu).toEqual({
      builds: 6,
      parts: [
        { id: "a", builds: 3 },
        { id: "b", builds: 2 },
      ],
    });
    expect(slots.memory).toEqual({ builds: 2, parts: [{ id: "m", builds: 2 }] });
    expect(slots.gpu).toEqual({ builds: 0, parts: [] });
    expect(slots.extras).toBeUndefined();
  });

  it("leaves out builds saved before the policy described this use", async () => {
    const { db, share } = database();
    share({ cpu: ["a"] }, "2026-12-01T00:00:00.000Z");
    share({ cpu: ["a"] }, "2026-12-02T00:00:00.000Z");
    expect((await popularParts(db)).slots.cpu).toEqual({ builds: 0, parts: [] });
  });

  it("has no public endpoint or page while the feature is off", async () => {
    const { db } = database();
    const env = { LISTS_DB: db, ASSETS: { fetch } } as unknown as Env;
    const res = await worker.fetch(new Request("https://mifrat.me/api/popular"), env, {
      waitUntil() {},
    });
    expect(POPULAR_ENABLED).toBe(false);
    expect(res.status).toBe(404);
  });

  it("folds a retired id into the product that replaced it", () => {
    const parts = [
      { id: "new", builds: 3 },
      { id: "x", builds: 4 },
      { id: "old", builds: 2 },
    ];
    expect(mergeAliases(parts, new Map([["old", "new"]]))).toEqual([
      { id: "new", builds: 5 },
      { id: "x", builds: 4 },
    ]);
  });
});
