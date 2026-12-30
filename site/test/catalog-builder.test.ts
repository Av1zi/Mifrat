import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { checkCompatibility, isProductCompatibleWithBuild } from "../src/build";
import { regionPrice } from "../src/offers";
import type { Product, SiteMeta } from "../src/types";

function catalog<T>(file: string): T {
  const url = new URL(`../../data/site/${file}.json`, import.meta.url);
  return JSON.parse(readFileSync(url, "utf8")) as T;
}

it("respects explicit socket labels in both picker directions and the builder", () => {
  const boards = catalog<Product[]>("motherboard");
  const errors: string[] = [];
  let checked = 0;
  for (const cpu of catalog<Product[]>("cpu")) {
    for (const motherboard of boards) {
      const a = cpu.specs?.socket;
      const b = motherboard.specs?.socket;
      if (!a || !b || b === "On-board") continue;
      const match = a === b;
      const conflict = checkCompatibility({ cpu, motherboard }, 0).some((i) => i.code === "socket");
      if (
        match === conflict ||
        isProductCompatibleWithBuild(cpu, "cpu", { motherboard }) !== match ||
        isProductCompatibleWithBuild(motherboard, "motherboard", { cpu }) !== match
      ) {
        errors.push(`${cpu.id} (${a}) / ${motherboard.id} (${b})`);
      }
      checked++;
    }
  }
  expect(checked).toBeGreaterThan(0);
  expect(errors.slice(0, 10)).toEqual([]);
}, 30000);

it("keeps builder prices aligned with both published regions and resolves retired IDs", () => {
  const meta = catalog<SiteMeta & { pid_aliases?: Record<string, string> }>("meta");
  const ids = new Set<string>();
  const errors: string[] = [];
  for (const category of meta.categories) {
    for (const p of catalog<Product[]>(category.id)) {
      if (ids.has(p.id)) errors.push(`duplicate ${p.id}`);
      ids.add(p.id);
      if (regionPrice(p, "main") !== (p.min_price ?? null)) errors.push(`regular ${p.id}`);
      if (regionPrice(p, "eilat") !== (p.eilat_min_price ?? null)) errors.push(`Eilat ${p.id}`);
    }
  }
  for (const [from, to] of Object.entries(meta.pid_aliases ?? {})) {
    if (!ids.has(to) || ids.has(from)) errors.push(`alias ${from} -> ${to}`);
  }
  expect(errors.slice(0, 10)).toEqual([]);
});
