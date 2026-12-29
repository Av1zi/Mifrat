import { readFileSync } from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import { mergeAliases } from "../src/popular";
import { countVisit as countBrowser, VISIT_KEY } from "../src/visit";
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
      days: [{ period: "2027-01-01", visitors: 3 }],
      months: [{ period: "2027-01", visitors: 2 }],
      all: 1,
    });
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
    expect(rows).toHaveLength(3);
    expect(rows.every((r) => r.value === "1")).toBe(true);
    expect(JSON.stringify(rows)).not.toMatch(/203\.0|secret-agent/);
  });
});

describe("counting in the browser", () => {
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

  it("is public, cacheable and read-only", async () => {
    const { db } = database();
    const env = { LISTS_DB: db, ASSETS: { fetch } } as unknown as Env;
    const get = (method: string) =>
      worker.fetch(new Request("https://mifrat.me/api/popular", { method }), env, {
        waitUntil() {},
      });
    const res = await get("GET");
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toContain("s-maxage=3600");
    expect((await get("POST")).status).toBe(405);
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
