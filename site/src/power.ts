/**
 * How much power a part can really draw, in watts.
 *
 * A CPU's official TDP is not its draw: an i9-14900K is a "125 W" part that
 * Intel lets run at 253 W. The estimate uses the maker's own sustained limit
 * (Intel maximum turbo power / PL2, AMD PPT), so a supply sized by it holds
 * under full load.
 *
 * Sources: Intel 14th gen reference guide and Core Ultra 200S Plus brief,
 * Intel PL2 lists for 10th, 11th and 13th gen and Core Ultra 200S, Intel's own
 * pages for the 12900K (241 W) and Xeon W3 / W7 / 600 (1.2 times the base),
 * thomas-krenn.com's list for the rest of 12th gen, AMD ("TDP x 1.35 is
 * the standard calculation" for Ryzen sockets), NVIDIA and AMD board power pages.
 */
import type { Product } from "./types";

function spec(p: Product, field: string): number | null {
  const value = p.specs?.[field];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function title(p: Product): string {
  return `${p.name} ${p.model ?? ""}`.toUpperCase();
}

export interface IntelModel {
  /** Desktop generation: 6 for i7-6700, 14 for i5-14400F. */
  gen: number;
  tier: number;
  suffix: string;
  sku: number;
}

/** "Core i5 14600KF" -> generation 14, tier 5, suffix KF. Null for anything else. */
export function intelCore(p: Product): IntelModel | null {
  const m = title(p).match(/\bI([3579])[- ]?(\d{4,5})([A-Z]{0,2})\b/);
  if (!m) return null;
  const digits = m[2];
  return {
    gen: Number(digits.slice(0, -3)),
    tier: Number(m[1]),
    suffix: m[3],
    sku: Number(digits.slice(-3)),
  };
}

/** Intel's PL2 / maximum turbo power for generations 10 to 14. */
function intelCoreLimit({ gen, tier, suffix, sku }: IntelModel): number | null {
  const low = suffix.startsWith("T");
  const fast = suffix.startsWith("K");
  if (gen === 10) {
    if (suffix.startsWith("X")) return null;
    if (fast) return tier === 5 ? 182 : tier === 7 && sku < 800 ? 229 : 250;
    if (low) return tier === 3 ? 55 : tier === 5 ? 92 : 123;
    return tier === 3 ? 90 : tier === 5 ? 134 : 224;
  }
  if (gen === 11) {
    if (fast) return 251;
    if (low) return tier === 5 ? 84 : 115;
    return tier === 5 ? 154 : 224;
  }
  if (gen < 12 || gen > 14) return null;
  if (low) return tier === 3 ? 69 : tier === 5 ? 92 : 106;
  if (gen === 12) {
    if (fast) return tier === 5 ? 150 : tier === 7 ? 190 : 241;
    return tier === 3 ? 89 : tier === 5 ? 117 : tier === 7 ? 180 : 202;
  }
  if (fast) return tier === 5 ? 181 : 253;
  if (tier === 3) return gen === 14 ? 110 : 89;
  if (tier === 5) return sku < 500 ? 148 : 154;
  return 219;
}

function coreUltraLimit(text: string): number | null {
  const m = text.match(/CORE ULTRA\s?([579])\s?(2\d\d)([A-Z]{0,2})\b/);
  if (!m) return null;
  const five = m[1] === "5";
  if (m[3].startsWith("K")) return five ? 159 : 250;
  if (m[3].startsWith("T")) return five ? 114 : 112;
  return five ? 121 : 182;
}

/** The most a CPU sustains at the maker's own limits; null when nothing is known. */
export function cpuPower(p: Product): number | null {
  const text = title(p);
  const tdp = spec(p, "tdp_w");

  const ultra = coreUltraLimit(text);
  if (ultra !== null) return ultra;
  const core = intelCore(p);
  const limit = core && intelCoreLimit(core);
  if (limit) return limit;

  if (/THREADRIPPER/.test(text)) return tdp;
  if (/\bRYZEN\b/.test(text) || (/EPYC/.test(text) && p.specs?.socket === "AM5")) {
    // Zen 3 parts AMD ships with a 76 W limit instead of 88 W.
    if (/\b(5600X?|5700X)\b/.test(text)) return 76;
    if (tdp === null) return /9950X3D2/.test(text) ? 270 : null;
    return Math.round(tdp * 1.35);
  }
  if (tdp === null) return null;
  // Xeon W boosts to 1.2 times its base power (Intel). The 1.25 for Core and
  // Pentium chips before 10th gen is the usual board default, not a maker figure.
  if (core || /PENTIUM|CELERON/.test(text)) return Math.round(tdp * 1.25);
  if (/XEON (W\d|6\d\dX?)\b/.test(text)) return Math.round(tdp * 1.2);
  return Math.round(tdp);
}

/** Board power by chip, for cards whose own sheet has none. */
const GPU_BOARD_POWER: Record<string, number> = {
  "GEFORCE RTX 5050": 130,
  "GEFORCE RTX 3070": 220,
  "GEFORCE RTX 3090": 350,
  "GEFORCE RTX 3050": 130,
  "GEFORCE GT 1030": 30,
  "GEFORCE GT 740": 64,
  "GEFORCE GT 730": 49,
  "GEFORCE GT 710": 19,
  "GEFORCE GT 610": 29,
  "RADEON RX 9070 GRE": 220,
  "RADEON RX 9060 XT": 160,
  "RADEON RX 9060": 132,
  "RADEON RX 9050": 92,
  "RADEON RX 7600 XT": 190,
  "RADEON AI PRO R9700": 300,
  "ARC PRO B50": 70,
  "RTX PRO 6000": 600,
  "RTX PRO 5500": 600,
  "RTX PRO 5000": 300,
  "RTX PRO 4500": 200,
  "RTX PRO 4000": 145,
  "RTX PRO 2000": 70,
  "RTX 6000 ADA": 300,
  "RTX 5880 ADA": 285,
  "RTX 5000 ADA": 250,
  "RTX 4500 ADA": 210,
  "RTX 4000 ADA": 130,
  "RTX 2000 ADA": 70,
  "RTX A6000": 300,
  "RTX A4500": 200,
  "RTX A2000": 70,
  "RTX A400": 50,
  "QUADRO GP 100": 235,
};

/** Board power of a graphics card: its own figure, else its chip's. */
export function gpuPower(p: Product): number | null {
  const own = spec(p, "tdp_w") ?? spec(p, "wattage_w");
  if (own !== null) return Math.round(own);
  const chip = String(p.specs?.chipset ?? "").toUpperCase();
  const text = title(p);
  if (chip === "RTX PRO 6000" && /MAX-?Q/.test(text)) return 300;
  if (chip === "RTX PRO 4000" && /\bSFF\b/.test(text)) return 70;
  if (chip === "GEFORCE RTX 3050" && spec(p, "memory_gb") === 6) return 70;
  return GPU_BOARD_POWER[chip] ?? null;
}

const BOARD_W = 50;
const MODULE_W = 5;
const M2_W = 8;
const SATA_SSD_W = 4;
const HDD_W = 10;
const FAN_W = 3;
const AIO_W = 20;
const AIR_COOLER_W = 5;

/** Modules in a memory kit: the listed count, else the "2×" some makers put in the model; null when neither says. */
export function memoryModules(p: Product): number | null {
  const listed = spec(p, "module_count");
  if (listed !== null) return listed;
  const named = `${p.specs?.model ?? ""}`.match(/(?:^|\s)([1248])\s?×/);
  return named ? Number(named[1]) : null;
}

/** Peak draw of one part, or null when it draws power we have no figure for. */
export function partPower(slotId: string, p: Product): number | null {
  switch (slotId) {
    case "psu":
    case "case":
      return 0;
    case "cpu":
      return cpuPower(p);
    case "gpu":
      return gpuPower(p);
    case "motherboard":
      return BOARD_W;
    case "memory":
      return MODULE_W * (memoryModules(p) ?? 1);
    case "storage":
      if (p.specs?.type === "HDD" || spec(p, "rpm")) return HDD_W;
      return /^M\.2/i.test(String(p.specs?.form_factor ?? "")) || p.specs?.nvme === true ? M2_W : SATA_SSD_W;
    case "cooler":
      // The cooler's tdp_w is what it can cool, never what it draws.
      if (p.specs?.fanless === true) return 0;
      return p.specs?.cooler_type === "Water" || spec(p, "radiator_size_mm") ? AIO_W : AIR_COOLER_W;
    default:
      return p.category === "case_fan" ? FAN_W * (spec(p, "quantity") ?? 1) : Math.round(spec(p, "wattage_w") ?? 0);
  }
}
