import { afterEach, describe, expect, it, vi } from "vitest";
import { loadQa } from "../src/api";
import { openQaCases } from "../src/qaCases";
import type { QaCase } from "../src/types";
import { renderQa } from "../src/views/qa";

vi.mock("../src/api", () => ({ loadQa: vi.fn(), loadSpecReport: async () => null }));
vi.mock("../src/titles", () => ({ setPageTitle: vi.fn() }));

afterEach(() => vi.unstubAllGlobals());

function qaCase(extra: Partial<QaCase> = {}): QaCase {
  return {
    kind: "spec_conflict",
    product_id: "p",
    category: "memory",
    vendor: "",
    field: "cas_latency",
    kept: 30,
    dropped: 32,
    offers: [],
    ...extra,
  };
}

describe("open QA cases", () => {
  it("does not present an effective override as unresolved work", () => {
    const fixed = qaCase({ fixed: true });
    const open = qaCase({ product_id: "open" });
    expect(openQaCases([fixed, open])).toEqual([open]);
  });

  it("preserves dismissed history without displaying it", () => {
    const cases = [qaCase({ dismissed: true }), qaCase()];
    expect(openQaCases(cases)).toEqual([cases[1]]);
    expect(cases).toHaveLength(2);
  });

  it("keeps an unapplied or reopened correction visible", () => {
    const open = qaCase({ fixed: false, dismissed: false });
    expect(openQaCases([open])).toEqual([open]);
  });

  it("excludes current proof resolutions but keeps shadow and reopened cases", () => {
    const resolved = qaCase({ auto_resolved: true });
    const shadow = qaCase({
      resolution: {
        state: "shadow",
        reason: "exact_manufacturer_spec",
        rule: "manufacturer_fan_performance",
      },
    });
    const reopened = qaCase({ auto_resolved: false });
    expect(openQaCases([resolved, shadow, reopened])).toEqual([shadow, reopened]);
  });
});

describe("public quality review", () => {
  it("labels the sample and uses the spec label for the case category", async () => {
    vi.mocked(loadQa).mockResolvedValue({
      generated_at: "2026-12-08",
      cases: [
        qaCase({ category: "case", field: "type", kept: "Mini ITX", dropped: "Mini Tower" }),
        qaCase({ category: "aio", field: "color", kept: "White", dropped: "Black" }),
        qaCase({ product_id: "reviewed", fixed: true }),
      ],
    });
    vi.stubGlobal("location", { hash: "#/qa" });
    const container = { innerHTML: "" } as HTMLElement;

    await renderQa(container, "en", "ILS");
    expect(container.innerHTML).toContain("Catalog quality review");
    expect(container.innerHTML).toContain("Showing examples of open cases");
    expect(container.innerHTML).toContain(">Liquid CPU Coolers</a>");
    expect(container.innerHTML).toContain(">Type</bdi>");
    expect(container.innerHTML).not.toContain("reviewed");

    await renderQa(container, "he", "ILS");
    expect(container.innerHTML).toContain(">סוג</bdi>");
    expect(container.innerHTML).not.toContain("סוג כונן");
  });
});
