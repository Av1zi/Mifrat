import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import {
  RECENT_LEAD_SNAPSHOTS,
  RECENT_WINDOW_DAYS,
  recentHistory,
  splitMeta,
} from "../scripts/split-data.mjs";
import { computeSignals, GAP_FILL_DAYS, SIGNAL_WINDOW_DAYS } from "../src/signals";
import type { PriceHistoryFile, SiteMeta } from "../src/types";

const SITE = path.resolve(import.meta.dirname, "../../data/site");
const read = <T>(file: string) => JSON.parse(readFileSync(path.join(SITE, file), "utf8")) as T;

describe("recentHistory", () => {
  it("covers what the signals read", () => {
    expect(RECENT_WINDOW_DAYS).toBeGreaterThanOrEqual(SIGNAL_WINDOW_DAYS);
    expect(RECENT_LEAD_SNAPSHOTS).toBeGreaterThanOrEqual(GAP_FILL_DAYS);
  });

  it.runIf(existsSync(path.join(SITE, "history")))(
    "gives exactly the same price drops as the full published history",
    () => {
      let signals = 0;
      for (const file of readdirSync(path.join(SITE, "history"))) {
        const full = read<PriceHistoryFile>(`history/${file}`);
        const recent = recentHistory(full);
        for (const days of [7, SIGNAL_WINDOW_DAYS]) {
          const expected = computeSignals(full, days);
          expect(computeSignals(recent, days), `${file} ${days}d`).toEqual(expected);
          signals += expected.size;
        }
      }
      expect(signals).toBeGreaterThan(0);
    }
  );

  it("copes with an empty history", () => {
    expect(recentHistory({ dates: [] } as unknown as PriceHistoryFile)).toEqual({ dates: [] });
  });
});

it("splitMeta moves the retired-id map out and keeps the rest", () => {
  const meta = { generated_at: "2026-12-30", skipped_vendors: [], categories: [] } as SiteMeta;
  expect(splitMeta({ ...meta, pid_aliases: { old: "new" } })).toEqual({
    meta,
    aliases: { old: "new" },
  });
  expect(splitMeta(meta)).toEqual({ meta, aliases: {} });
});
