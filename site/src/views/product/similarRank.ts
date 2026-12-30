import { eilatStock, regionMinPrice } from "../../offers";
import { specValue } from "../../specs";
import type { Product, Region, SpecValue } from "../../types";
import { rawText } from "./text";

type Read = (p: Product) => SpecValue | undefined;

interface Trait {
  read: Read;
  /** Share of the likeness score. */
  weight: number;
  /** Numbers count as closer the smaller their ratio; everything else must match. */
  numeric?: boolean;
  /** A known, different value rules the product out (a DDR4 kit is no stand-in for DDR5). */
  must?: boolean;
}

const spec = (key: string, weight: number, more: Omit<Trait, "read" | "weight"> = {}): Trait => ({
  read: (p) => specValue(p, key),
  weight,
  ...more,
});

const isWorkstationGpu: Read = (p) =>
  /\b(pro|quadro|firepro|nvs|ada|rtx a\d+|rtx \d000)\b/i.test(rawText(specValue(p, "chipset")));

/** The stores name one drive's interface many ways; the kind is what a buyer picks. */
const driveKind: Read = (p) => {
  if (specValue(p, "type") === "HDD" || specValue(p, "rpm")) return "hdd";
  const text = `${rawText(specValue(p, "interface"))} ${p.name}`;
  if (specValue(p, "nvme") === true || /nvme|pcie/i.test(text)) return "nvme";
  return "sata";
};

/** 3.5" and 2.5" are spelled several ways too; M.2 lengths fit the same slots. */
const driveSize: Read = (p) => /m\.2|3\.5|2\.5/i.exec(rawText(specValue(p, "form_factor")))?.[0].toLowerCase() ?? null;

/** What makes two parts of a category alike, most telling first. */
const TRAITS: Record<string, Trait[]> = {
  gpu: [spec("chipset", 6), spec("memory_gb", 2, { numeric: true }), spec("fan_count", 0.5), spec("color", 0.5), { read: isWorkstationGpu, weight: 0, must: true }],
  cpu: [spec("socket", 3), spec("series", 3), spec("core_family", 2), spec("core_count", 2, { numeric: true }), spec("boost_clock_ghz", 1, { numeric: true })],
  motherboard: [spec("socket", 2, { must: true }), spec("memory_type", 1, { must: true }), spec("chipset", 4), spec("form_factor", 2), spec("wireless", 1), spec("memory_slots", 1)],
  memory: [spec("memory_type", 1, { must: true }), spec("form_factor", 1, { must: true }), spec("registered", 0, { must: true }), spec("total_gb", 4, { numeric: true }), spec("module_count", 2), spec("speed_mhz", 2, { numeric: true }), spec("cas_latency", 1, { numeric: true }), spec("lighting", 1), spec("color", 0.5)],
  storage: [{ read: driveKind, weight: 2, must: true }, { read: driveSize, weight: 1, must: true }, spec("capacity_gb", 5, { numeric: true }), spec("pcie_gen", 2), spec("read_speed_mbs", 1, { numeric: true })],
  psu: [spec("type", 1, { must: true }), spec("wattage_w", 5, { numeric: true }), spec("efficiency", 2), spec("modular", 1), spec("atx_version", 1), spec("color", 0.5)],
  case: [spec("rackmount", 0, { must: true }), spec("type", 3), spec("color", 1.5), spec("volume_l", 1, { numeric: true }), spec("side_panel", 1), spec("lighting", 0.5), spec("psu_included", 1)],
  case_fan: [spec("size_mm", 3, { must: true }), spec("quantity", 2), spec("led", 1.5), spec("color", 1), spec("pwm", 0.5), spec("rpm_max", 0.5, { numeric: true })],
  cpu_cooler: [spec("cooler_type", 2, { must: true }), spec("radiator_size_mm", 4), spec("height_mm", 1, { numeric: true }), spec("fan_count", 1), spec("lighting", 1), spec("color", 1)],
};

const MAX_SHOWN = 8;
/** Dearer than this against the viewed part is a different purchase. */
const MAX_PRICE_RATIO = 1.4;
const MIN_PRICE_RATIO = 0.4;
/** From here up two parts are the same kind of thing, not only the same category. */
const ALIKE = 0.5;
/** Practically the same specs: worth showing however much cheaper it is. */
const TWIN = 0.75;

/** 0..1: how alike two parts are on the traits known for the viewed one; null when one rules the other out. */
function likeness(base: Product, other: Product): number | null {
  let got = 0;
  let max = 0;
  for (const { read, weight, numeric, must } of TRAITS[base.category] ?? []) {
    const a = read(base);
    const b = read(other);
    const ta = rawText(a).toLowerCase();
    const tb = rawText(b).toLowerCase();
    if (ta === "") continue;
    if (must && tb !== "" && ta !== tb) return null;
    max += weight;
    if (ta === tb) got += weight;
    else if (numeric && typeof a === "number" && typeof b === "number" && a > 0 && b > 0) {
      got += weight * Math.max(0, 1 - Math.abs(Math.log2(b / a)) * 1.5);
    }
  }
  return max === 0 ? null : got / max;
}

/** 1 at the same price, falling faster above it than below it. */
function priceFit(ratio: number): number {
  return ratio <= 1 ? 1 - 0.5 * Math.log2(1 / ratio) : 1 - Math.log(ratio) / Math.log(MAX_PRICE_RATIO);
}

/**
 * Up to eight parts a visitor would weigh against this one: the same model or
 * the same key specs first, at about its price or less. Graphics cards keep
 * one place for another chip that costs about the same, and fill up with those
 * when few cards share the chip.
 */
export function similarProducts(product: Product, all: Product[], region: Region): Product[] {
  const ownRegional = regionMinPrice(product, region);
  const ownMain = regionMinPrice(product, "main");
  const alike: Array<{ p: Product; score: number }> = [];
  const others: Array<{ p: Product; score: number }> = [];
  for (const p of all) {
    if (p.id === product.id) continue;
    if (region === "eilat" ? !p.in_stock && eilatStock(p) !== true : !p.in_stock) continue;
    const like = likeness(product, p);
    if (like === null) continue;
    const regional = regionMinPrice(p, region);
    const own = regional !== null && ownRegional !== null ? ownRegional : ownMain;
    const price = own === ownRegional && regional !== null ? regional : regionMinPrice(p, "main");
    if (price === null) continue;
    const ratio = own === null ? 1 : price / own;
    if (ratio > MAX_PRICE_RATIO || (ratio < MIN_PRICE_RATIO && like < TWIN)) continue;
    // A part with no price in the visitor's region ranks after those that have one.
    const fit = priceFit(ratio) - (regional === null ? 0.5 : 0);
    if (like >= ALIKE) alike.push({ p, score: like * 0.65 + fit * 0.35 });
    else others.push({ p, score: like * 0.3 + fit * 0.7 });
  }
  const best = (list: Array<{ p: Product; score: number }>): Product[] =>
    list.sort((a, b) => b.score - a.score || a.p.id.localeCompare(b.p.id)).map((x) => x.p);
  if (product.category !== "gpu") return best(alike).slice(0, MAX_SHOWN);
  const alternatives = best(others);
  const same = best(alike).slice(0, alternatives.length > 0 ? MAX_SHOWN - 1 : MAX_SHOWN);
  return [...same, ...alternatives.slice(0, MAX_SHOWN - same.length)];
}
