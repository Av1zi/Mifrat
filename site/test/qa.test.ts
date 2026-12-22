import { afterEach, describe, expect, it, vi } from "vitest";
import { loadQa } from "../src/api";
import { openQaCases } from "../src/qaCases";
import { categoryHash, productHash } from "../src/state";
import type { QaCase } from "../src/types";
import { renderQa } from "../src/views/qa";

vi.mock("../src/api", () => ({ loadQa: vi.fn(), loadSpecReport: async () => null }));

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

function stubHash(hash: string): void {
  vi.stubGlobal("location", { hash });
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

describe("admin quality review", () => {
  it("labels the sample and uses the spec label for the case category", async () => {
    stubHash("#quality");
    vi.mocked(loadQa).mockResolvedValue({
      generated_at: "2026-12-08",
      cases: [
        qaCase({ category: "case", field: "type", kept: "Mini ITX", dropped: "Mini Tower" }),
        qaCase({ category: "aio", field: "color", kept: "White", dropped: "Black" }),
        qaCase({ product_id: "reviewed", fixed: true }),
      ],
    });
    const container = { innerHTML: "" } as HTMLElement;

    await renderQa(container, "en", "ILS");
    expect(container.innerHTML).toContain("Showing examples of open cases");
    expect(container.innerHTML).toContain(">Liquid CPU Coolers</a>");
    expect(container.innerHTML).toContain(">Type</bdi>");
    expect(container.innerHTML).not.toContain("reviewed");

    await renderQa(container, "he", "ILS");
    expect(container.innerHTML).toContain(">סוג</bdi>");
    expect(container.innerHTML).not.toContain("סוג כונן");
  });

  it("filters cases from the quality hash and links to customer pages", async () => {
    stubHash("#quality?kind=naming_conflict");
    vi.mocked(loadQa).mockResolvedValue({
      generated_at: "2026-12-08",
      cases: [
        qaCase({
          product_id: "spec",
          category: "case",
          field: "type",
          kept: "Mini ITX",
          dropped: "Mini Tower",
        }),
        qaCase({
          product_id: "named",
          kind: "naming_conflict",
          category: "aio",
          titles: ["First name", "Second name"],
        }),
      ],
      identity_counts: { naming_conflict: 1 },
    });
    const container = { innerHTML: "" } as HTMLElement;

    await renderQa(container, "en", "ILS");

    expect(container.innerHTML).toContain('href="#quality"');
    expect(container.innerHTML).toContain('href="#quality?kind=naming_conflict"');
    expect(container.innerHTML).toContain('href="#quality?kind=spec_conflict"');
    expect(container.innerHTML).toContain(`href="/${productHash("aio", "named")}"`);
    expect(container.innerHTML).toContain(`href="/${categoryHash("aio")}"`);
    expect(container.innerHTML).not.toContain('href="#/');
    expect(container.innerHTML).toContain("Second name");
    expect(container.innerHTML).not.toContain("Mini ITX");
  });

  it("shows a visible failure when the admin QA fetch rejects", async () => {
    stubHash("#quality");
    vi.mocked(loadQa).mockRejectedValueOnce(new Error("qa offline"));
    const container = { innerHTML: "" } as HTMLElement;

    await renderQa(container, "en", "ILS");

    expect(container.innerHTML).toContain("state--error");
    expect(container.innerHTML).toContain('data-action="reload"');
    expect(container.innerHTML).toContain("qa offline");
    expect(container.innerHTML).not.toContain('class="qa-list"');
  });

  it("recovers with a real open case and no optional report", async () => {
    stubHash("#quality");
    vi.mocked(loadQa).mockResolvedValueOnce({
      generated_at: "2026-12-08",
      cases: [qaCase({ product_id: "recovered-case" })],
    });
    const container = { innerHTML: "" } as HTMLElement;

    await renderQa(container, "en", "ILS");

    expect(container.innerHTML).toContain("recovered-case");
    expect(container.innerHTML).not.toContain("Spec coverage");
  });
});
