import { describe, expect, it } from "vitest";
import { alertMessage, dailyReport } from "../src/ops/report";
import {
  checkFindings,
  evaluate,
  expectedNight,
  israelParts,
  nightStart,
  vendorHealth,
} from "../src/ops/rules";
import type { OpsCheck, OpsChecks, OpsCrawl, OpsStatus, OpsVendor } from "../src/ops/types";

const VENDORS: OpsVendor[] = [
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
    id: "onepc",
    label: "1PC",
    host: "home",
    active: true,
    min_rows: 1600,
    due_utc: "04:00",
    dropped: null,
  },
  {
    id: "ksp",
    label: "KSP",
    host: "home",
    active: true,
    min_rows: 800,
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
  {
    id: "yahav",
    label: "YahavPC",
    host: "cloud",
    active: true,
    min_rows: 800,
    due_utc: "06:00",
    dropped: null,
  },
  {
    id: "plonter",
    label: "Plonter",
    host: "cloud",
    active: false,
    min_rows: 1800,
    due_utc: "06:00",
    dropped: "2026-09-29",
  },
];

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
    new: 3,
    missing: 1,
    gone: 2,
    returned: 0,
    price_changes: 5,
    ...extra,
  };
}

function catalog(extra: Partial<OpsStatus["catalog"]> = {}): OpsStatus["catalog"] {
  return {
    generated_at: "2026-11-12T05:25:00+00:00",
    products: 4396,
    listings: 7075,
    skipped_vendors: [],
    review_queue: 1272,
    vendors: {},
    categories: {},
    qa: {},
    spec_counts: {},
    ...extra,
  };
}

/** A night where every active vendor crawled between 21:40 and 02:10 UTC. */
function status(
  crawls: Partial<Record<string, OpsCrawl[]>> = {},
  extra: Partial<OpsStatus> = {}
): OpsStatus {
  const night: Record<string, OpsCrawl[]> = {
    tms: [crawl("tms", "2026-11-11T21:40:00+00:00")],
    onepc: [crawl("onepc", "2026-11-12T00:04:00+00:00")],
    ksp: [crawl("ksp", "2026-11-12T00:56:00+00:00", { keys: 900 })],
    ivory: [crawl("ivory", "2026-11-12T02:10:00+00:00", { keys: 620 })],
    yahav: [crawl("yahav", "2026-11-12T02:09:00+00:00", { keys: 1047 })],
    plonter: [crawl("plonter", "2026-09-27T03:00:00+00:00")],
  };
  return {
    schema: 1,
    generated_at: "2026-11-12T05:30:00+00:00",
    window_days: 60,
    vendors: VENDORS,
    first_snapshot: {},
    crawls: { ...night, ...crawls } as Record<string, OpsCrawl[]>,
    catalog: catalog(),
    ...extra,
  };
}

/** 10:00 Israel time on 2026-11-12 (winter, UTC+2) = 08:00 UTC. */
const TEN_AM = new Date("2026-11-12T08:00:00Z");

describe("night window", () => {
  it("a night starts at 21:00 UTC", () => {
    expect(nightStart(new Date("2026-11-12T08:00:00Z")).toISOString()).toBe(
      "2026-11-11T21:00:00.000Z"
    );
    expect(nightStart(new Date("2026-11-12T22:00:00Z")).toISOString()).toBe(
      "2026-11-12T21:00:00.000Z"
    );
  });

  it("before a vendor's due time the previous night is the one expected", () => {
    const tms = VENDORS[0];
    // 23:00 UTC: tonight's TMS run may still be going; last night must be done.
    expect(expectedNight(tms, new Date("2026-11-12T23:00:00Z")).toISOString()).toBe(
      "2026-11-11T21:00:00.000Z"
    );
    // 05:00 UTC: tonight's run (due 04:00) must exist.
    expect(expectedNight(tms, new Date("2026-11-13T05:00:00Z")).toISOString()).toBe(
      "2026-11-12T21:00:00.000Z"
    );
  });
});

describe("vendor health", () => {
  it("a crawl since 21:00 UTC is fresh", () => {
    expect(vendorHealth(status(), VENDORS[0], TEN_AM).state).toBe("fresh");
  });

  it("judges by crawl time, not file name: TMS in the 11-11 file is last night's", () => {
    const s = status({
      tms: [
        crawl("tms", "2026-11-10T22:23:00+00:00", {
          file_day: "2026-11-11",
          misfiled: true,
          crawls_in_file: 2,
        }),
        crawl("tms", "2026-11-11T21:30:00+00:00", { file_day: "2026-11-11", crawls_in_file: 2 }),
      ],
    });
    const h = vendorHealth(s, VENDORS[0], TEN_AM);
    expect(h.state).toBe("fresh");
    expect(h.notes.join(" ")).toContain("2 crawls in one file");
  });

  it("no crawl since the night began, after the due time, is missing", () => {
    const s = status({ ksp: [crawl("ksp", "2026-11-07T20:12:00+00:00", { keys: 923 })] });
    expect(vendorHealth(s, VENDORS[2], TEN_AM).state).toBe("missing");
  });

  it("before the due time tonight's crawl is only late", () => {
    const s = status();
    // 2026-11-12 23:30 UTC: tonight's night began 21:00; TMS due 04:00.
    const h = vendorHealth(s, VENDORS[0], new Date("2026-11-12T23:30:00Z"));
    // Last night's crawl exists, so the expected night is last night: fresh.
    expect(h.state).toBe("fresh");
  });

  it("a suspect crawl is partial", () => {
    const s = status({
      onepc: [crawl("onepc", "2026-11-12T00:04:00+00:00", { suspect: "900 items, floor 1600" })],
    });
    expect(vendorHealth(s, VENDORS[1], TEN_AM).state).toBe("partial");
  });

  it("a stale flag from a crawl just before midnight UTC is no note; 2+ days behind is", () => {
    const fresh = status(
      {},
      {
        catalog: catalog({
          generated_at: "2026-11-13T03:31:00+00:00",
          vendors: { onepc: { listings: 2281, stale: 2281, last_seen: "2026-11-12" } },
        }),
      }
    );
    expect(vendorHealth(fresh, VENDORS[1], TEN_AM).notes.join(" ")).not.toContain("stale");
    const behind = status(
      {},
      {
        catalog: catalog({
          generated_at: "2026-11-13T03:31:00+00:00",
          vendors: { onepc: { listings: 2281, stale: 2281, last_seen: "2026-11-10" } },
        }),
      }
    );
    expect(vendorHealth(behind, VENDORS[1], TEN_AM).notes.join(" ")).toContain(
      "2026-11-10 snapshot"
    );
  });

  it("a dropped vendor is never missing", () => {
    expect(vendorHealth(status(), VENDORS[5], TEN_AM).state).toBe("dropped");
  });

  it("a paused vendor retains last-crawl evidence without claiming a nightly deadline", () => {
    const vendor = { ...VENDORS[2], paused: "Recovery failed; timers disabled" };
    const s = status({ ksp: [crawl("ksp", "2026-11-07T20:12:00Z")] });
    const h = vendorHealth(s, vendor, TEN_AM);
    expect(h.state).toBe("paused");
    expect(h.tonight).toBeNull();
    expect(h.last?.start).toBe("2026-11-07T20:12:00Z");
    expect(h.notes).toContain(vendor.paused);
  });
});

describe("findings", () => {
  it("a healthy night has none", () => {
    expect(evaluate(status(), TEN_AM)).toEqual([]);
  });

  it("all home vendors missing is one Nano finding, not three", () => {
    const old = "2026-11-09T22:00:00+00:00";
    const s = status({
      tms: [crawl("tms", old)],
      onepc: [crawl("onepc", old)],
      ksp: [crawl("ksp", old, { keys: 900 })],
    });
    const keys = evaluate(s, TEN_AM).map((f) => f.key);
    expect(keys).toEqual(["nano-down"]);
  });

  it("one missing vendor is its own finding", () => {
    const s = status({ ksp: [crawl("ksp", "2026-11-07T20:12:00+00:00", { keys: 923 })] });
    const f = evaluate(s, TEN_AM);
    expect(f.map((x) => x.key)).toEqual(["missing:ksp"]);
    expect(f[0].severity).toBe("high");
    // 11-07 20:12 -> 11-12 08:00 UTC is 4.5 days.
    expect(f[0].detail).toContain("4 days ago (923 items)");
  });

  it("a paused source stays visible and does not mask missing active home vendors", () => {
    const s = status(
      { tms: [], onepc: [], ksp: [] },
      {
        vendors: VENDORS.map((v) =>
          v.id === "ksp" ? { ...v, paused: "Nov 22 recovery failed; timers disabled" } : v
        ),
      }
    );
    const findings = evaluate(s, TEN_AM);
    expect(findings.map((f) => f.key)).toEqual(["nano-down", "paused:ksp"]);
    expect(findings.find((f) => f.key === "nano-down")?.detail).not.toContain("KSP");
    expect(findings.find((f) => f.key === "paused:ksp")?.detail).toContain("timers disabled");
    const message = dailyReport(s, findings, TEN_AM);
    expect(message.message).toContain("KSP     paused");
    expect(message.message).not.toContain("KSP     not scraped");
    expect(message.priority).toBe(3);
  });

  it("an owner-reviewed pause persists despite a crawl, while fresh block evidence stays urgent", () => {
    const s = status(
      {},
      {
        vendors: VENDORS.map((v) =>
          v.id === "ksp" ? { ...v, paused: "Recovery needs owner review" } : v
        ),
      }
    );
    const findings = evaluate(s, TEN_AM, {
      nanoRuns: {
        ksp: { vendor: "ksp", at: TEN_AM.toISOString(), ok: false, outcome: "blocked" },
      },
    });
    expect(findings.map((f) => f.key)).toEqual(["blocked:ksp", "paused:ksp"]);
    expect(findings[0].severity).toBe("urgent");
    expect(vendorHealth(s, s.vendors[2], TEN_AM).state).toBe("paused");
  });

  it("all home vendors paused is not a Nano outage and is not all OK", () => {
    const s = status(
      {},
      {
        vendors: VENDORS.map((v) =>
          v.host === "home" ? { ...v, paused: "Owner-reviewed collection pause" } : v
        ),
      }
    );
    const findings = evaluate(s, TEN_AM);
    expect(findings.map((f) => f.key)).toEqual(["paused:ksp", "paused:onepc", "paused:tms"]);
    expect(dailyReport(s, findings, TEN_AM).priority).toBe(3);
  });

  it("a stale report is a finding (a dead pipeline cannot look healthy)", () => {
    const s = status({}, { generated_at: "2026-11-10T05:30:00+00:00" });
    expect(evaluate(s, TEN_AM).map((f) => f.key)).toContain("report-stale");
  });

  it("a blocked Nano run is urgent", () => {
    const f = evaluate(status(), TEN_AM, {
      nanoRuns: {
        ksp: {
          vendor: "ksp",
          at: "2026-11-12T01:00:00Z",
          ok: false,
          outcome: "blocked",
          detail: "HTTP 403",
        },
      },
    });
    expect(f[0]).toMatchObject({ key: "blocked:ksp", severity: "urgent" });
  });
  it("Eilat/detail failures remain separate from successful regular prices", () => {
    const findings = evaluate(status(), TEN_AM, {
      nanoRuns: {
        ksp: { vendor: "ksp", at: "2026-11-12T01:00:00Z", ok: true, outcome: "ok" },
        ksp_eilat: {
          vendor: "ksp_eilat",
          at: "2026-11-12T01:20:00Z",
          ok: false,
          outcome: "blocked",
        },
        ksp_detail: {
          vendor: "ksp_detail",
          at: "2026-11-12T03:00:00Z",
          ok: false,
          outcome: "failed",
        },
      },
    });
    expect(findings.map((f) => f.key)).toEqual(["blocked:ksp_eilat", "run-failed:ksp_detail"]);
    expect(findings[0].title).toBe("KSP Eilat blocked the scraper");
    expect(findings[0].detail).toContain("Regular prices are a separate snapshot");
    expect(dailyReport(status(), findings, TEN_AM).message).toContain("KSP Eilat blocked");
  });
  it("reports paused and missing Eilat prices without calling regular scrapes missing", () => {
    const s = status(
      {},
      {
        catalog: catalog({
          eilat: {
            ivory: { state: "missing", last_seen: null, paused: "HTTP 403; paused" },
            ksp: { state: "missing", last_seen: null },
          },
        }),
      }
    );
    const findings = evaluate(s, TEN_AM);
    expect(findings.map((f) => f.key)).toEqual(["eilat:ivory", "eilat:ksp"]);
    expect(dailyReport(s, findings, TEN_AM).message).toContain("Ivory Eilat fetch paused");
    // Before this night's due time the absent channel has time to run.
    const pending = evaluate(s, new Date("2026-11-12T01:00:00Z"));
    expect(pending.map((f) => f.key)).not.toContain("eilat:ksp");
  });

  it("separates a full Ivory pass from the number of verified prices", () => {
    const ivory = {
      state: "partial",
      last_seen: "2026-11-12",
      measurements: {
        listing_count: 683,
        attempted_count: 683,
        priced_count: 676,
        fresh_price_count: 676,
        detail_matches: 676,
      },
    };
    const result = evaluate(status({}, { catalog: catalog({ eilat: { ivory } }) }), TEN_AM);
    const warning = result.find((f) => f.key === "eilat:ivory");
    expect(warning?.detail).toContain("683/683");
    expect(warning?.detail).toContain("676/683");
    ivory.state = "stale";
    ivory.measurements.attempted_count = 676;
    ivory.measurements.priced_count = 683;
    ivory.measurements.detail_matches = 683;
    const cached = evaluate(status({}, { catalog: catalog({ eilat: { ivory } }) }), TEN_AM);
    expect(cached.map((f) => f.key)).toContain("eilat:ivory");
  });

  it("reports how many Ivory listings still lack a settled Eilat answer", () => {
    const ivory = {
      state: "partial",
      last_seen: "2026-11-12",
      measurements: {
        listing_count: 654,
        checked_count: 650,
        priced_count: 640,
        fresh_price_count: 640,
        detail_matches: 640,
      },
    };
    const find = () =>
      evaluate(status({}, { catalog: catalog({ eilat: { ivory } }) }), TEN_AM).find(
        (f) => f.key === "eilat:ivory"
      );
    expect(find()?.detail).toContain("650/654");
    expect(find()?.detail).toContain("640 have one");
    ivory.state = "fresh";
    expect(find()).toBeUndefined();
  });

  it("accepts a full Ivory rotation only with a current batch and complete detail matches", () => {
    const ivory = {
      state: "stale",
      last_seen: "2026-11-12",
      measurements: {
        listing_count: 618,
        priced_count: 618,
        fresh_price_count: 330,
        detail_matches: 618,
      },
    };
    const warnings = () =>
      evaluate(status({}, { catalog: catalog({ eilat: { ivory } }) }), TEN_AM).filter(
        (f) => f.key === "eilat:ivory"
      );
    expect(warnings()).toHaveLength(0);
    ivory.measurements.fresh_price_count = 0;
    expect(warnings()).toHaveLength(1);
    ivory.measurements.fresh_price_count = 330;
    ivory.measurements.priced_count = 617;
    expect(warnings()).toHaveLength(1);
    ivory.state = "partial";
    ivory.measurements.priced_count = 618;
    expect(warnings()).toHaveLength(1);
  });

  it("a retired Eilat channel keeps its reason but raises no daily warning", () => {
    const s = status(
      {},
      {
        catalog: catalog({
          eilat: {
            ivory: { state: "missing", last_seen: null, dropped: "13x403; retired 2026-11-25" },
            ksp: { state: "missing", last_seen: null },
          },
        }),
      }
    );
    const findings = evaluate(s, TEN_AM);
    expect(findings.map((f) => f.key)).toEqual(["eilat:ksp"]);
    expect(dailyReport(s, findings, TEN_AM).message).not.toContain("Ivory Eilat");
  });

  it("site down and API flood are urgent; deploy lag is high", () => {
    const keys = evaluate(status(), TEN_AM, {
      siteOk: false,
      abuseHits: 500,
      deployedCatalogAt: "2026-11-11T05:25:00+00:00",
    }).map((f) => `${f.severity}:${f.key}`);
    expect(keys).toEqual(["urgent:abuse", "urgent:site-down", "high:deploy-behind"]);
  });

  it("a double crawl and a delisting spike warn", () => {
    const s = status({
      ivory: [
        crawl("ivory", "2026-11-12T02:10:00+00:00", { keys: 600, gone: 40, crawls_in_file: 2 }),
      ],
    });
    const keys = evaluate(s, TEN_AM).map((f) => f.key);
    expect(keys).toEqual(["delist-spike:ivory:2026-11-12", "double:ivory:2026-11-12"]);
  });

  it("a failed normalize after the report: 'missing' says it is unverified (2026-11-13)", () => {
    // Report built 05:30, Ivory scraped later but normalize failed 06:41, so
    // the report never saw the crawl.
    const s = status({ ivory: [crawl("ivory", "2026-11-11T02:10:00+00:00", { keys: 620 })] });
    const f = evaluate(s, TEN_AM, {
      normalizeRun: {
        conclusion: "failure",
        at: "2026-11-12T06:41:00Z",
        url: "https://github.com/run/1",
        failedStep: "check_extract",
      },
    });
    expect(f.map((x) => x.key)).toEqual(["missing:ivory", "normalize-failed"]);
    expect(f[0].detail).toContain("Unverified");
    expect(f[1].detail).toContain('at "check_extract"');

    // A failure older than the report adds the finding but no caveat.
    const old = evaluate(s, TEN_AM, {
      normalizeRun: { conclusion: "failure", at: "2026-11-12T05:00:00Z", url: "u" },
    });
    expect(old.find((x) => x.key === "missing:ivory")?.detail).not.toContain("Unverified");
    expect(
      evaluate(status(), TEN_AM, {
        normalizeRun: { conclusion: "success", at: "2026-11-12T05:28:00Z", url: "u" },
      })
    ).toEqual([]);
  });

  it("a skipped active vendor is high", () => {
    const s = status({}, { catalog: catalog({ skipped_vendors: ["yahav", "plonter"] }) });
    expect(evaluate(s, TEN_AM).map((f) => f.key)).toContain("skipped:yahav");
  });
});

function check(name: string, extra: Partial<OpsCheck> = {}): OpsCheck {
  return {
    name,
    level: "quality",
    title: name,
    status: "pass",
    exit: 0,
    seconds: 1,
    since: null,
    nights: 0,
    detail: "",
    ...extra,
  };
}

function checks(rows: OpsCheck[]): OpsChecks {
  return {
    schema: 1,
    generated_at: "2026-11-12T05:28:00+00:00",
    night: "2026-11-12",
    suite: "publish",
    escalate_nights: 3,
    blocked: false,
    checks: rows,
  };
}

describe("catalog QA findings", () => {
  it("includes critical identity and compatibility findings in the daily report", () => {
    const s = status(
      {},
      {
        catalog: catalog({
          qa_summary: {
            open_product_fields: 2,
            reopened_reviews: 1,
            legacy_unverified: 0,
            sampled_open_by_kind: {},
            critical: [
              {
                key: "mixed",
                title: "Mixed product needs identity review",
                detail: "Different fan models",
              },
              {
                key: "core-compatibility",
                title: "A product has a core compatibility gap",
                detail: "Socket unknown",
              },
            ],
          },
        }),
      }
    );
    const findings = evaluate(s, TEN_AM);
    expect(findings.filter((f) => f.key.startsWith("qa:"))).toHaveLength(2);
    const report = dailyReport(s, findings, TEN_AM);
    expect(report.message).toContain("Mixed product needs identity review");
    expect(report.message).toContain("A product has a core compatibility gap");
    expect(report.priority).toBe(3);
  });
});

describe("check warnings (scripts/run_checks.py)", () => {
  it("passing checks and no checks file add nothing", () => {
    expect(checkFindings(null)).toEqual([]);
    expect(checkFindings(checks([check("ledgers")]))).toEqual([]);
    expect(evaluate(status(), TEN_AM, { checks: checks([check("ledgers")]) })).toEqual([]);
  });

  it("a quality warning is a warn finding with a key that survives nights", () => {
    const warn = check("ledgers", {
      title: "Ledgers point at live data",
      status: "warn",
      exit: 1,
      since: "2026-11-12T05:28:00+00:00",
      nights: 1,
      detail:
        "line one\n  [fail] qa_dismissed keys with no case: 299 > budget 10\n[check-ledgers] 4 failure(s)",
    });
    const [f] = evaluate(status(), TEN_AM, { checks: checks([warn]) });
    expect(f).toMatchObject({
      key: "check:ledgers",
      severity: "warn",
      title: "Check warning: Ledgers point at live data",
    });
    expect(f.detail).toContain("The site still published.");
    expect(f.detail).toContain("299 > budget 10");
    expect(f.detail).not.toContain("line one");
  });

  it("is urgent once open for escalate_nights nights, never before", () => {
    const at = (nights: number) =>
      checkFindings(
        checks([
          check("golden", { status: "warn", exit: 1, nights, since: "2026-11-10T05:00:00+00:00" }),
        ])
      )[0];
    expect(at(2).severity).toBe("warn");
    expect(at(3).severity).toBe("urgent");
    expect(at(3).detail).toContain("for 3 nights (since 2026-11-10)");
    expect(at(5).severity).toBe("urgent");
  });

  it("a failed (blocking) check is not a warning finding: normalize-failed covers it", () => {
    const blocked = check("population", { level: "integrity", status: "fail", exit: 1, nights: 1 });
    expect(checkFindings(checks([blocked]))).toEqual([]);
  });
});

describe("daily report", () => {
  it("all OK is silent (priority 2)", () => {
    const msg = dailyReport(status(), [], TEN_AM);
    expect(msg.priority).toBe(2);
    expect(msg.title).toContain("all OK");
    expect(msg.message.split("\n").filter((l) => l.startsWith("✅"))).toHaveLength(5);
    expect(msg.message).not.toContain("Plonter");
  });

  it("a late cloud start (GitHub cron delay) stays silent but is shown", () => {
    const s = status({
      ivory: [crawl("ivory", "2026-11-12T05:10:00+00:00", { keys: 623, outside_window: true })],
    });
    const msg = dailyReport(s, evaluate(s, TEN_AM), TEN_AM);
    expect(msg.priority).toBe(2);
    expect(msg.message).toContain("✅ Ivory");
    expect(msg.message).toContain("late start");
  });

  it("a double crawl is not OK", () => {
    const s = status({
      tms: [
        crawl("tms", "2026-11-11T21:30:00+00:00", { crawls_in_file: 2, file_day: "2026-11-11" }),
      ],
    });
    const msg = dailyReport(s, evaluate(s, TEN_AM), TEN_AM);
    expect(msg.priority).toBe(3);
    expect(msg.message).toContain("⚠️ TMS");
  });

  it("a missing vendor buzzes (priority 3) and names its last crawl", () => {
    const s = status({ ksp: [crawl("ksp", "2026-11-07T20:12:00+00:00", { keys: 923 })] });
    const msg = dailyReport(s, evaluate(s, TEN_AM), TEN_AM);
    expect(msg.priority).toBe(3);
    expect(msg.message).toContain("❌ KSP");
    expect(msg.message).toContain("last 11-07 22:12 (923)");
  });

  it("shows Israel time, DST-correct", () => {
    // 2026-08-12 is summer (UTC+3): a 21:30 UTC crawl reads 00:30.
    const summer = status(
      { tms: [crawl("tms", "2026-08-11T21:30:00+00:00")] },
      { generated_at: "2026-08-12T05:00:00+00:00" }
    );
    const msg = dailyReport(summer, [], new Date("2026-08-12T07:00:00Z"));
    expect(msg.message).toContain("00:30");
  });

  it("stays under ntfy's message cap", () => {
    const many = Array.from({ length: 400 }, (_, i) => ({
      key: `x${i}`,
      severity: "warn" as const,
      title: "a long problem title ".repeat(4),
      detail: "",
    }));
    expect(dailyReport(status(), many, TEN_AM).message.length).toBeLessThanOrEqual(3500);
  });
});

describe("alerts", () => {
  it("maps severity to ntfy priority", () => {
    const f = { key: "k", severity: "urgent" as const, title: "Site is down", detail: "x" };
    expect(alertMessage(f, "open").priority).toBe(5);
    expect(alertMessage({ ...f, severity: "high" }, "open").priority).toBe(4);
    expect(alertMessage(f, "remind").title).toBe("Still open: Site is down");
    expect(alertMessage(f, "resolved")).toMatchObject({
      priority: 2,
      title: "Resolved: Site is down",
    });
  });
});

describe("Israel clock", () => {
  it("10:00 Israel is 08:00 UTC in winter and 07:00 UTC in summer", () => {
    expect(israelParts(new Date("2026-11-12T08:00:00Z")).hour).toBe(10);
    expect(israelParts(new Date("2026-11-12T07:00:00Z")).hour).toBe(9);
    expect(israelParts(new Date("2026-07-12T07:00:00Z")).hour).toBe(10);
    expect(israelParts(new Date("2026-07-12T08:00:00Z")).hour).toBe(11);
  });
});
