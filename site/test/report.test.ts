import { readFileSync } from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import { handleAdmin, type OpsEnv } from "../ops-worker";
import {
  DONE_KEEP_DAYS,
  listReports,
  markReport,
  MAX_REPORTS_PER_DAY,
  openReports,
  parseReport,
  pruneReports,
  saveReport,
} from "../report-worker";
import { dailyReport } from "../src/ops/report";
import type { OpsStatus } from "../src/ops/types";
import { REPORT_LIMITS, type ReportInput } from "../src/report";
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
  return { sqlite, db };
}

const NOW = new Date("2026-12-31T12:00:00.000Z");
const SPEC: ReportInput = {
  kind: "spec",
  product: "model:cpu:ryzen-5-7600",
  category: "cpu",
  field: "core_count",
  shown: "",
  fix: "6",
  source: "amd.com/ryzen-7600",
  note: "",
};
const BUG: ReportInput = {
  kind: "bug",
  note: "התפריט לא נפתח",
  page: "/#/build",
  device: "390x844",
};

describe("reading a report", () => {
  it("keeps the known fields, trimmed, and drops the rest", () => {
    expect(parseReport({ ...SPEC, fix: " 6 ", ip: "203.0.113.9" })).toEqual(SPEC);
    expect(parseReport(BUG)).toEqual(BUG);
  });

  it("refuses reports nobody could act on and malformed ones", () => {
    for (const bad of [
      null,
      [],
      { ...SPEC, fix: "", note: " " },
      { ...SPEC, field: "" },
      { ...SPEC, product: "a/b" },
      { ...SPEC, category: "<b>" },
      { ...SPEC, source: 5 },
      { ...SPEC, fix: "x".repeat(REPORT_LIMITS.fix + 1) },
      { ...BUG, note: "  " },
      { ...BUG, kind: "other" },
    ]) {
      expect(parseReport(bad)).toBeNull();
    }
  });
});

describe("stored reports", () => {
  it("lists open reports first, and marks and reopens them", async () => {
    const { db } = database();
    await saveReport(db, SPEC, NOW);
    await saveReport(db, BUG, new Date(NOW.getTime() + 1000));
    const [bug, spec] = await listReports(db);
    expect(bug).toEqual({ ...BUG, id: bug.id, at: "2026-12-31T12:00:01.000Z" });
    expect(await markReport(db, { id: bug.id, done: true }, NOW)).toBe(200);
    expect(await openReports(db)).toBe(1);
    expect((await listReports(db)).map((r) => r.id)).toEqual([spec.id, bug.id]);
    expect(await markReport(db, { id: bug.id, done: false }, NOW)).toBe(200);
    expect(await openReports(db)).toBe(2);
  });

  it("never touches other rows of the shared table", async () => {
    const { sqlite, db } = database();
    sqlite.exec("INSERT INTO ops_meta VALUES ('daily_report', '2026-12-31')");
    expect(await markReport(db, { id: "../daily_report", done: true }, NOW)).toBe(400);
    expect(await markReport(db, { id: "2026-12-31T12:00:00.000Z:00000000", done: true }, NOW)).toBe(
      404
    );
    await pruneReports(db, new Date("2030-01-01"));
    expect(sqlite.prepare("SELECT COUNT(*) AS n FROM ops_meta").get()).toEqual({ n: 1 });
  });

  it("deletes handled reports after the promised time and keeps open ones", async () => {
    const { db } = database();
    await saveReport(db, SPEC, NOW);
    await saveReport(db, BUG, NOW);
    const [first] = await listReports(db);
    await markReport(db, { id: first.id, done: true }, NOW);
    const days = (n: number) => new Date(NOW.getTime() + n * 86_400_000);
    await pruneReports(db, days(DONE_KEEP_DAYS - 1));
    expect(await listReports(db)).toHaveLength(2);
    await pruneReports(db, days(DONE_KEEP_DAYS + 1));
    expect((await listReports(db)).map((r) => r.id)).not.toContain(first.id);
    expect(await openReports(db)).toBe(1);
  });

  it("stops at the site-wide daily limit and starts again the next day", async () => {
    const { db } = database();
    for (let i = 0; i < MAX_REPORTS_PER_DAY; i++) expect(await saveReport(db, BUG, NOW)).toBe(true);
    expect(await saveReport(db, BUG, NOW)).toBe(false);
    expect(await saveReport(db, BUG, new Date("2027-01-01T00:00:00Z"))).toBe(true);
  });
});

describe("POST /api/report", () => {
  let ip = 0;
  const send = (
    db: StatsDb,
    body: unknown,
    origin = "https://mifrat.me",
    headers: Record<string, string> = {}
  ) =>
    worker.fetch(
      new Request(`${origin}/api/report`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "cf-connecting-ip": `203.0.113.${++ip}`,
          "user-agent": "secret-agent",
          ...headers,
        },
        body: JSON.stringify(body),
      }),
      { LISTS_DB: db, ASSETS: { fetch } } as unknown as Env,
      { waitUntil() {} }
    );

  it("stores what the form sent and nothing about the sender", async () => {
    const { sqlite, db } = database();
    expect((await send(db, SPEC)).status).toBe(204);
    const rows = sqlite.prepare("SELECT value FROM ops_meta").all();
    expect(rows).toHaveLength(1);
    expect(JSON.parse(rows[0].value as string)).toEqual(SPEC);
  });

  it("never answers success for a report it did not store", async () => {
    const { db } = database();
    expect((await send(db, { ...SPEC, fix: "" })).status).toBe(400);
    expect(
      (await send(db, SPEC, "https://mifrat.me", { "sec-fetch-site": "cross-site" })).status
    ).toBe(403);
    expect((await send(db, SPEC, "https://mifrat.avizi.workers.dev")).status).toBe(403);
    for (let i = 0; i < MAX_REPORTS_PER_DAY; i++) await saveReport(db, BUG, new Date());
    expect((await send(db, SPEC)).status).toBe(429);
  });

  it("accepts a report with every field full of Hebrew", async () => {
    const { db } = database();
    const full = {
      ...SPEC,
      shown: "א".repeat(300),
      fix: "א".repeat(200),
      source: "א".repeat(500),
      note: "א".repeat(1000),
    };
    expect((await send(db, full)).status).toBe(204);
  });
});

describe("/api/admin/reports", () => {
  const call = (db: StatsDb, init: RequestInit = {}, auth = true) =>
    handleAdmin(
      "/api/admin/reports",
      new Request("https://mifrat.me/api/admin/reports", {
        ...init,
        headers: {
          ...(auth ? { authorization: `Basic ${btoa("x:pw")}` } : {}),
          ...(init.headers as object),
        },
      }),
      { LISTS_DB: db, ADMIN_PASSWORD: "pw", ASSETS: { fetch } } as unknown as OpsEnv
    );

  it("needs the password to read and to mark, and refuses other sites", async () => {
    const { db } = database();
    await saveReport(db, SPEC, NOW);
    const [{ id }] = await listReports(db);
    const mark = { method: "POST", body: JSON.stringify({ id, done: true }) };
    expect((await call(db, {}, false)).status).toBe(401);
    expect((await call(db, mark, false)).status).toBe(401);
    expect((await call(db, { ...mark, headers: { origin: "https://evil.example" } })).status).toBe(
      403
    );
    expect(await openReports(db)).toBe(1);
    expect((await call(db, mark)).status).toBe(200);
    expect(await openReports(db)).toBe(0);
    const { reports } = (await (await call(db)).json()) as { reports: { id: string }[] };
    expect(reports.map((r) => r.id)).toEqual([id]);
    expect((await call(db, { method: "DELETE" })).status).toBe(405);
  });
});

it("the daily report says how many reports wait, without raising its priority", () => {
  const status = {
    generated_at: NOW.toISOString(),
    vendors: [],
    crawls: {},
    catalog: { products: 0, listings: 0, skipped_vendors: [], qa: {}, vendors: {}, categories: {} },
  } as unknown as OpsStatus;
  expect(dailyReport(status, [], NOW, 2).message).toContain("Visitor reports waiting: 2");
  expect(dailyReport(status, [], NOW, 2).priority).toBe(dailyReport(status, [], NOW).priority);
  expect(dailyReport(status, [], NOW).message).not.toContain("Visitor reports");
});
