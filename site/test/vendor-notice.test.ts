import { describe, expect, it } from "vitest";
import schedule from "../../scraper/ksp_schedule.json";
import { dismissNotice, kspNotice, vendorNotices, yahavNotice } from "../src/ui/vendorNotice";

describe("KSP temporary notice", () => {
  it("shows both languages while KSP is paused", () => {
    expect(kspNotice("en").value).toContain("temporarily paused");
    expect(kspNotice("he").value).toContain("מופסקים זמנית");
  });
  it("does not disappear just because the planned restart date elapsed", () => {
    expect(
      kspNotice("en", { vendor_updated_at: { ksp: "2026-11-16T01:00:00Z" }, skipped_vendors: [] })
        .value
    ).toContain("Last price update: 16 Nov");
    expect(
      kspNotice("en", { vendor_updated_at: { ksp: "invalid" }, skipped_vendors: [] }).value
    ).toContain("temporarily paused");
  });
  it("clears only when a KSP crawl after the restart is published", () => {
    expect(
      kspNotice("en", { vendor_updated_at: { ksp: schedule.resume_after }, skipped_vendors: [] })
        .value
    ).toBe("");
  });
  it("says prices are unavailable once the catalog stops carrying them", () => {
    const meta = { skipped_vendors: ["ksp"] };
    expect(kspNotice("en", meta).value).toContain("KSP prices are currently unavailable.");
    expect(kspNotice("he", meta).value).toContain("מחירי KSP אינם זמינים כרגע.");
  });
  it("does not promise a past restart date after a failed attempt", () => {
    const notice = kspNotice("en", undefined, new Date("2026-11-23T10:00:00Z")).value;
    expect(notice).toContain("temporarily paused");
    expect(notice).not.toContain("planned for");
  });
});

describe("YahavPC snapshot expiry notice", () => {
  it("appears only when the source has been skipped and clears on recovery", () => {
    expect(yahavNotice("en", { skipped_vendors: ["yahav"] }).value).toContain(
      "prices are currently unavailable"
    );
    expect(yahavNotice("he", { skipped_vendors: ["yahav"] }).value).toContain("אינם זמינים כרגע");
    expect(yahavNotice("en", { skipped_vendors: [] }).value).toBe("");
  });
});

describe("both stores missing", () => {
  it("says it once, in one line", () => {
    const meta = { skipped_vendors: ["ksp", "yahav"] };
    const en = vendorNotices("en", meta).value;
    expect(en).toContain("KSP and YahavPC prices are currently unavailable.");
    expect(en.match(/<aside/g)).toHaveLength(1);
    expect(vendorNotices("he", meta).value).toContain("מחירי KSP ו־YahavPC אינם זמינים כרגע.");
  });
});

describe("dismissing the store notice", () => {
  it("hides the whole strip until another store drops out", () => {
    const down = { skipped_vendors: ["ksp"] };
    const strip = vendorNotices("en", down).value;
    const key = /data-dismiss-notice="([^"]+)"/.exec(strip)?.[1] ?? "";
    expect(strip).toContain("KSP prices are currently unavailable.");
    dismissNotice(key);
    expect(vendorNotices("en", down).value).toBe("");
    expect(vendorNotices("he", down).value).toBe("");
    // Before the catalog info loads, a dismissed strip does not flash back.
    expect(vendorNotices("en").value).toBe("");
    expect(vendorNotices("en", { skipped_vendors: ["ksp", "yahav"] }).value).toContain("YahavPC");
  });
});
