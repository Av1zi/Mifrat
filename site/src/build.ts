import { boardSize, listedBoardSizes, supportedBoardSizes } from "./formFactors";
import { cpuPower, gpuPower, intelCore, memoryModules, partPower } from "./power";
import type { Product } from "./types";

export interface BuildSlot {
  id: string;
  categories: string[];
  label: { he: string; en: string };
  choose: { he: string; en: string };
  /** 2–4 letter chip code for the builder table's thumb column. */
  code: string;
}

export const BUILD_SLOTS: BuildSlot[] = [
  {
    id: "cpu",
    categories: ["cpu"],
    label: { he: "מעבד", en: "CPU" },
    choose: { he: "בחירת מעבד", en: "Choose A CPU" },
    code: "CPU",
  },
  {
    id: "cooler",
    categories: ["cpu_cooler"],
    label: { he: "קירור מעבד", en: "CPU Cooler" },
    choose: { he: "בחירת קירור מעבד", en: "Choose A CPU Cooler" },
    code: "CLR",
  },
  {
    id: "motherboard",
    categories: ["motherboard"],
    label: { he: "לוח אם", en: "Motherboard" },
    choose: { he: "בחירת לוח אם", en: "Choose A Motherboard" },
    code: "MB",
  },
  {
    id: "memory",
    categories: ["memory"],
    label: { he: "זיכרון", en: "Memory" },
    choose: { he: "בחירת זיכרון", en: "Choose Memory" },
    code: "RAM",
  },
  {
    id: "storage",
    categories: ["storage"],
    label: { he: "אחסון", en: "Storage" },
    choose: { he: "בחירת אחסון", en: "Choose Storage" },
    code: "SSD",
  },
  {
    id: "gpu",
    categories: ["gpu"],
    label: { he: "כרטיס מסך", en: "Video Card" },
    choose: { he: "בחירת כרטיס מסך", en: "Choose A Video Card" },
    code: "GPU",
  },
  {
    id: "case",
    categories: ["case"],
    label: { he: "מארז", en: "Case" },
    choose: { he: "בחירת מארז", en: "Choose A Case" },
    code: "CASE",
  },
  {
    id: "psu",
    categories: ["psu"],
    label: { he: "ספק כוח", en: "Power Supply" },
    choose: { he: "בחירת ספק כוח", en: "Choose A Power Supply" },
    code: "PSU",
  },
  {
    id: "extras",
    categories: [
      "case_fan",
      "accessories",
      "other",
    ],
    label: { he: "תוספות", en: "Accessories" },
    choose: { he: "בחירת תוספת", en: "Choose Accessories" },
    code: "EXT",
  },
];

export function slotForCategory(category: string): BuildSlot | null {
  return BUILD_SLOTS.find((s) => s.categories.includes(category)) ?? null;
}

/**
 * Typed-spec reads. Units live in the field name (`tdp_w`, `length_mm`, ...),
 * so these need no string parsing — the compatibility engine reads the same
 * schema fields the pipeline writes.
 */
export function numSpec(p: Product, fields: string[]): number | null {
  for (const field of fields) {
    const value = p.specs?.[field];
    if (typeof value === "number" && Number.isFinite(value)) return value;
  }
  return null;
}

/** Scalar spec as display text ("" for a missing/complex value). */
function specText(p: Product, field: string): string {
  const value = p.specs?.[field];
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return "";
  return String(value);
}

/*
============================================================================
Compatibility helpers.

These are intentionally forgiving:
- If we know both sides and they conflict, hide/warn.
- If data is missing, do NOT pretend we know better.
Once the scrape pipeline improves, we can make this stricter.
============================================================================
*/

const SOCKET_TOKENS = [
  "LGA3647", "LGA4189", "LGA4677", "LGA4710", "SWRX8", "LGA775", "LGA1954",
  "LGA2011V3",
  "LGA20113",
  "LGA2011",
  "LGA1851",
  "LGA1700",
  "LGA1200",
  "LGA1151",
  "LGA1150",
  "LGA1155",
  "LGA1156",
  "LGA1366",
  "LGA2066",
  "AM5",
  "AM4",
  "AM3",
  "AM2",
  "AM1",
  "STR5",
  "STRX4",
  "TR4",
  "SP5",
  "SP3",
];

const CHIPSET_SOCKET: Record<string, string> = {
  // AMD AM4
  A320: "AM4",
  B350: "AM4",
  X370: "AM4",
  B450: "AM4",
  X470: "AM4",
  A520: "AM4",
  B550: "AM4",
  X570: "AM4",

  // AMD AM5
  A620: "AM5",
  B650: "AM5",
  X670: "AM5",
  X670E: "AM5",
  B840: "AM5",
  B850: "AM5",
  X870: "AM5",
  X870E: "AM5",

  // Intel LGA1700
  H610: "LGA1700",
  B660: "LGA1700",
  H670: "LGA1700",
  Z690: "LGA1700",
  B760: "LGA1700",
  H770: "LGA1700",
  Z790: "LGA1700",

  // Intel LGA1851
  H810: "LGA1851",
  B860: "LGA1851",
  Z890: "LGA1851",

  // Intel LGA1200
  Z490: "LGA1200",
  B460: "LGA1200",
  H470: "LGA1200",
  H410: "LGA1200",
  H510: "LGA1200",
  B560: "LGA1200",
  H570: "LGA1200",
  Z590: "LGA1200",

  // Intel LGA1151
  Z390: "LGA1151",
  H370: "LGA1151",
  B365: "LGA1151",
  B360: "LGA1151",
  H310: "LGA1151",
  Z370: "LGA1151",
  B250: "LGA1151",
  H270: "LGA1151",
  Z270: "LGA1151",
  Z170: "LGA1151",
  H170: "LGA1151",
  B150: "LGA1151",
  H110: "LGA1151",

  // HEDT / workstation
  X299: "LGA2066",
  X399: "TR4",
  TRX40: "STRX4",
  WRX80: "SWRX8",
  TRX50: "STR5",
  WRX90: "STR5",
};

const CHIPSET_TOKENS = Object.keys(CHIPSET_SOCKET).sort(
  (a, b) => b.length - a.length
);

function upperCompact(value: unknown): string {
  if (value === undefined || value === null) return "";
  return String(value)
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "");
}

function unique(values: string[]): string[] {
  return Array.from(new Set(values));
}

function socketTokensFromText(text?: string | null): string[] {
  let v = upperCompact(text);
  if (!v) return [];

  const found: string[] = [];
  if (v.includes("LGA115X")) found.push("LGA1150", "LGA1151", "LGA1155", "LGA1156");

  for (const token of SOCKET_TOKENS) {
    if (v.includes(token)) {
      found.push(token);

      // Remove it so shorter overlapping tokens do not also match.
      v = v.split(token).join("");
    }
  }

  return found;
}

function chipsetSocketFromText(text?: string | null): string | null {
  const v = upperCompact(text);
  if (!v) return null;

  for (const token of CHIPSET_TOKENS) {
    if (v.includes(token)) {
      return CHIPSET_SOCKET[token];
    }
  }

  return null;
}

/** Socket tokens from typed spec fields (string or `sockets: list[str]`). */
function socketTokensFromSpec(p: Product, fields: string[]): string[] {
  const values: string[] = [];
  for (const field of fields) {
    const value = p.specs?.[field];
    if (typeof value === "string") values.push(...socketTokensFromText(value));
    else if (Array.isArray(value)) {
      for (const item of value) values.push(...socketTokensFromText(String(item)));
    }
  }
  return unique(values);
}

/** Socket from the model number, for a CPU whose sheet and title name none.
A series this doesn't know stays unknown. */
export function inferCpuSockets(p: Product): string[] {
  const text = `${p.brand ?? ""} ${p.model ?? ""} ${p.name}`.toUpperCase();

  if (text.includes("THREADRIPPER")) {
    const m = text.match(/THREADRIPPER\s*(?:PRO\s*)?(\d)\d{3}(W?)/);
    if (!m) return [];
    // PRO models end in WX, except the 2000 series (2990WX), which has no PRO.
    const pro = m[2] === "W";

    if (m[1] === "9" || m[1] === "7") return ["STR5"];
    if (m[1] === "5") return ["SWRX8"];
    if (m[1] === "3") return [pro ? "SWRX8" : "STRX4"];
    if (m[1] === "2" || m[1] === "1") return ["TR4"];

    return [];
  }

  if (text.includes("RYZEN")) {
    const m = text.match(/RYZEN\s?(?:\d\s?)?(?:PRO\s?)?(\d{4})/);
    if (m) {
      const first = m[1][0];

      if (["7", "8", "9"].includes(first)) return ["AM5"];
      if (["1", "2", "3", "4", "5"].includes(first)) return ["AM4"];
    }

    return [];
  }

  if (text.includes("CORE ULTRA")) {
    // Series 2 desktop only: later Core Ultra desktop chips change socket.
    return /CORE ULTRA\s?\d\s?2\d\d/.test(text) ? ["LGA1851"] : [];
  }

  // Generation = the digits before the last three: 8700 -> 8, 13600 -> 13.
  // X models (7820X, 10900X) are workstation chips on another socket.
  const intel = text.match(/I[3579][- ]?(\d{1,2})\d{3}(?![\dX])/);
  if (intel) {
    const gen = parseInt(intel[1], 10);

    if (gen >= 12 && gen <= 14) return ["LGA1700"];
    if (gen === 10 || gen === 11) return ["LGA1200"];
    if (gen >= 7 && gen <= 9) return ["LGA1151"];
  }

  return [];
}

function cpuSocketsForProduct(p: Product): string[] {
  const fromSpecs = socketTokensFromSpec(p, ["socket"]);
  if (fromSpecs.length > 0) return fromSpecs;

  const fromText = socketTokensFromText(`${p.name} ${p.model ?? ""}`);
  if (fromText.length > 0) return fromText;

  return inferCpuSockets(p);
}

function motherboardSocketsForProduct(p: Product): string[] {
  const fromSpecs = socketTokensFromSpec(p, ["socket"]);
  if (fromSpecs.length > 0) return fromSpecs;

  const fromChipsetAttr = chipsetSocketFromText(specText(p, "chipset"));
  if (fromChipsetAttr) return [fromChipsetAttr];

  const fromTextChipset = chipsetSocketFromText(
    `${p.name} ${p.model ?? ""}`
  );

  if (fromTextChipset) return [fromTextChipset];

  return socketTokensFromText(`${p.name} ${p.model ?? ""}`);
}

function coolerSocketsForProduct(p: Product): string[] {
  const fromSpecs = socketTokensFromSpec(p, ["sockets", "socket"]);

  const fromText = socketTokensFromText(`${p.name} ${p.model ?? ""}`);

  const all = [...fromSpecs, ...fromText];
  // Same mounting holes: a cooler for one of these fits its twin, and most
  // sheets were written before the newer socket existed.
  if (all.includes("LGA1700") || all.includes("LGA1851")) all.push("LGA1700", "LGA1851");
  if (all.some((token) => /^LGA(115\d|1200)$/.test(token))) {
    all.push("LGA1150", "LGA1151", "LGA1155", "LGA1156", "LGA1200");
  }
  return unique(all);
}

function memoryTypeForProduct(p: Product): string | null {
  const fromSpecs = specText(p, "memory_type").match(/DDR\s?([345])/i);
  if (fromSpecs) return `DDR${fromSpecs[1]}`;

  const source = [p.name, p.model ?? ""]
    .join(" ")
    .toUpperCase();

  const m = source.match(/DDR\s?([345])/);
  return m ? `DDR${m[1]}` : null;
}

function hasCommonValue(a: string[], b: string[]): boolean {
  return a.some((value) => b.includes(value));
}

function gpuLengthForProduct(p: Product): number | null {
  return numSpec(p, ["length_mm"]);
}

function caseMaxGpuLength(p: Product): number | null {
  return numSpec(p, ["max_gpu_length_mm"]);
}

function memoryCapacityGb(p: Product): number | null {
  return numSpec(p, ["total_gb"]);
}

function boardMemoryMaxGb(p: Product): number | null {
  return numSpec(p, ["memory_max_gb"]);
}

/** GPU too long for the case (or vice versa) when both sizes are known. */
function gpuFitsCase(gpu: Product, case_: Product): boolean {
  const card = gpuLengthForProduct(gpu);
  const max = caseMaxGpuLength(case_);
  if (card === null || max === null) return true;
  return card <= max;
}

/*
============================================================================
Physical and electrical fits the pipeline has data for — board form factor vs case, cooler height vs case clearance,
AIO radiator vs case support, RAM speed vs board support, and the GPU's
PSU recommendation. Same forgiving rule as above: only both-sides-known
conflicts are raised.
============================================================================
*/

/** The board's size in canonical spelling ("mATX" -> "Micro-ATX"). */
function boardFormFactor(p: Product): string | null {
  return boardSize(specText(p, "form_factor"));
}

/**
 * A case that lists ATX also takes Micro-ATX and Mini-ITX (same mounting
 * holes), so only a board larger than every listed size is a conflict.
 */
function boardFitsCase(board: Product, case_: Product): boolean {
  const boardFactor = boardSize(specText(board, "form_factor"));
  const supported = supportedBoardSizes(case_.specs?.mb_form_factors);
  if (!boardFactor || supported.length === 0) return true;
  return supported.includes(boardFactor);
}

/** Tallest cooler the case takes vs the cooler's own height. */
function coolerFitsCase(cooler: Product, case_: Product): boolean {
  const height = numSpec(cooler, ["height_mm"]);
  const max = numSpec(case_, ["max_cooler_height_mm"]);
  if (height === null || max === null) return true;
  return height <= max;
}

/** Radiator sizes the case lists ({"360 mm": 1, ...} -> [360, ...]). */
function caseRadiatorSizes(p: Product): number[] {
  const value = p.specs?.radiator_support;
  if (!value || typeof value !== "object" || Array.isArray(value)) return [];
  const sizes = new Set<number>();
  for (const key of Object.keys(value as Record<string, unknown>)) {
    const match = key.match(/(\d{2,3})/);
    if (match) sizes.add(Number(match[1]));
  }
  return [...sizes];
}

/**
 * Radiators come in two widths: 120 mm fans (120/240/360/480) and 140 mm fans
 * (140/280/420/560). A wide one needs a wide mount, so a 360 mm place does not
 * take a 280 mm radiator; a narrow one fits a wide place at least as long.
 */
function aioFitsCase(aio: Product, case_: Product): boolean {
  const radiator = numSpec(aio, ["radiator_size_mm"]);
  // One listing writes 278 for 280.
  const sizes = caseRadiatorSizes(case_).map((size) => (size === 278 ? 280 : size));
  // {"None": 1}: the shop page says the case takes no radiator at all.
  if (radiator !== null && Object.keys(case_.specs?.radiator_support ?? {}).some((key) => /^none$/i.test(key))) return false;
  if (radiator === null || sizes.length === 0) return true;
  const wide = (size: number): boolean => size % 140 === 0;
  return sizes.some((size) => size >= radiator && (wide(size) || !wide(radiator)));
}

/** Kit speed above every speed the board lists is a likely no-boot. */
function boardMaxSpeed(board: Product): number | null {
  const listed: number[] = [];
  for (const field of ["memory_speeds", "speed"]) {
    const value = board.specs?.[field];
    const items = Array.isArray(value) ? value : value ? [value] : [];
    for (const item of items) {
      const match = String(item).match(/(\d{3,5})/);
      if (match) listed.push(Number(match[1]));
    }
  }
  const max = listed.length ? Math.max(...listed) : null;
  // Some sheets give only the slowest standard speed, which is not a maximum.
  const base = { DDR4: 2400, DDR5: 4800 }[memoryTypeForProduct(board) ?? ""];
  return max !== null && base && max <= base ? null : max;
}

function memorySpeedFitsBoard(memory: Product, board: Product): boolean {
  const speed = numSpec(memory, ["speed_mhz"]);
  const max = boardMaxSpeed(board);
  return speed === null || max === null || speed <= max;
}

/** The card's own PSU recommendation vs the selected supply. */
function psuMeetsGpuRecommendation(psu: Product, gpu: Product): boolean {
  const capacity = numSpec(psu, ["wattage_w"]);
  const recommended = numSpec(gpu, ["recommended_psu_w"]);
  if (capacity === null || recommended === null) return true;
  return capacity >= recommended;
}

/** Peak draw of one part, 0 when unknown (see power.ts). */
export function knownPartWattage(slotId: string, p: Product): number {
  return partPower(slotId, p) ?? 0;
}

/*
============================================================================
Compatibility issues for already-selected build parts.
============================================================================
*/

/** "note" is worth knowing but is not a problem: it never changes the verdict. */
type CompatLevel = "note" | "warn" | "err";

export type CompatCode =
  | "socket"
  | "memoryType"
  | "memoryMax"
  | "memorySlots"
  | "memorySpeed"
  | "gpuLength"
  | "boardForm"
  | "coolerHeight"
  | "radiator"
  | "coolerSocket"
  | "psuLow"
  | "psuHeadroom"
  | "psuGpu"
  | "chipset"
  | "bios"
  | "boardCpu"
  | "memoryCpu"
  | "memoryForm"
  | "memoryRegistered"
  | "m2Slots"
  | "m2Sata"
  | "sataPorts"
  | "driveInterface"
  | "driveBays"
  | "driveBays25"
  | "psuSata"
  | "gpuSlots"
  | "rearConnectors"
  | "coolerPower"
  | "runsHot"
  | "noCooler"
  | "noDisplay"
  | "gpuPlugs"
  | "gpuAdapter"
  | "psuSize"
  | "psuFit"
  | "powerUnknown";

/** A language-neutral finding; i18n.ts `compatMessage` renders the text. */
export interface CompatIssue {
  level: CompatLevel;
  code: CompatCode;
  params: Record<string, string | number | null>;
}

/** A missing conflict alone cannot certify that a check had enough data. */
export function canConfirmFit(code: CompatCode, parts: Record<string, Product>, lists: Map<string, Product[]>): boolean {
  const { cpu, motherboard, cooler, psu } = parts;
  const enclosure = parts.case;
  const kits = lists.get("memory") ?? [];
  const cards = lists.get("gpu") ?? [];
  switch (code) {
    case "socket": return hasCommonValue(cpuSocketsForProduct(cpu), motherboardSocketsForProduct(motherboard));
    case "memoryType": {
      // A kit that doesn't say how many modules it has is two at most.
      const modules = kits.reduce((sum, p) => sum + (memoryModules(p) ?? 2), 0);
      return !!memoryTypeForProduct(motherboard) && boardMemoryMaxGb(motherboard) !== null &&
        modules <= (numSpec(motherboard, ["memory_slots"]) ?? 2) &&
        kits.every((p) => memoryTypeForProduct(p) && memoryCapacityGb(p) !== null);
    }
    case "memorySpeed": return boardMaxSpeed(motherboard) !== null && kits.every((p) => numSpec(p, ["speed_mhz"]) !== null);
    case "gpuLength": return caseMaxGpuLength(enclosure) !== null && cards.every((p) => gpuLengthForProduct(p) !== null);
    case "boardForm": return !!boardFormFactor(motherboard) && supportedBoardSizes(enclosure.specs?.mb_form_factors).length > 0;
    case "coolerSocket": return hasCommonValue(cpuSocketsForProduct(cpu), coolerSocketsForProduct(cooler));
    case "coolerHeight": {
      const radiator = numSpec(cooler, ["radiator_size_mm"]);
      if (radiator !== null) return caseRadiatorSizes(enclosure).length > 0 && aioFitsCase(cooler, enclosure);
      return numSpec(cooler, ["height_mm"]) !== null && numSpec(enclosure, ["max_cooler_height_mm"]) !== null;
    }
    case "m2Slots": {
      const drives = lists.get("storage") ?? [];
      return drives.every((p) => isM2(p) || (!!specText(p, "form_factor") && isSata(p))) &&
        (!drives.some(isM2) || boardM2Slots(motherboard) !== null) &&
        (drives.every(isM2) || numSpec(motherboard, ["sata_ports"]) !== null);
    }
    case "psuGpu": return numSpec(psu, ["wattage_w"]) !== null && cards.every((p) => numSpec(p, ["recommended_psu_w"]) !== null);
    case "psuLow": return numSpec(psu, ["wattage_w"]) !== null && !!cpu && partPower("cpu", cpu) !== null &&
      cards.every((p) => partPower("gpu", p) !== null);
    default: return false;
  }
}

export interface Selection { slotId: string; product: Product }

function selected(items: readonly Selection[], slot: string, fallback?: Product): Product[] {
  const list = items.filter((item) => item.slotId === slot).map((item) => item.product);
  return list.length || !fallback ? list : [fallback];
}

/*
============================================================================
Conflicts the socket and the sizes alone do not show.
============================================================================
*/

function titleOf(p: Product): string {
  return `${p.brand ?? ""} ${p.name} ${p.model ?? ""}`.toUpperCase();
}

/** Boards sold with the processor soldered on, whatever socket the sheet names. */
function hasBuiltInCpu(board: Product): boolean {
  return /ON-?BOARD/i.test(specText(board, "socket")) ||
    /\bBD\d{3}I\b|\bMODT\b|\bHM\d{2,3}\b/.test(titleOf(board));
}

function boardChipset(board: Product): string {
  const listed = upperCompact(specText(board, "chipset")).replace(/^(INTEL|AMD)/, "");
  if (listed) return listed;
  const text = upperCompact(`${board.name} ${board.model ?? ""}`);
  return CHIPSET_TOKENS.find((token) => text.includes(token)) ?? "";
}

/**
 * Same socket, still the wrong pair. "err" and "warn" mean the maker rules the
 * pair out; "note" means it works, but older stock may need a BIOS update.
 */
function cpuChipsetFinding(cpu: Product, board: Product): CompatIssue | null {
  const chipset = boardChipset(board);
  const socket = cpuSocketsForProduct(cpu)[0];
  if (!chipset || !socket) return null;
  const text = titleOf(cpu);
  const finding = (level: CompatLevel): CompatIssue => ({
    level,
    code: level === "note" ? "bios" : "chipset",
    params: { chipset },
  });

  if (socket === "AM4") {
    const ryzen = text.match(/RYZEN\s?\d?\s?(?:PRO\s?)?(\d)\d{3}(G?)/);
    const apu = !ryzen || ryzen[2] === "G";
    const series = ryzen ? Number(ryzen[1]) : 0;
    const bristol = /\bA\d{1,2}-\d{4}/.test(text);
    if (/^(A520|B550)$/.test(chipset) && (series < 3 || (series === 3 && apu))) return finding("warn");
    if (/^X570S?$/.test(chipset) && (series < 2 || (series === 2 && apu))) return finding("warn");
    if (/^(B450|X470)$/.test(chipset) && bristol) return finding("warn");
    if (/^[ABX][34]\d0$/.test(chipset) && series >= 4) return finding("note");
    return null;
  }
  if (socket === "AM5") {
    const newest = /9850X3D|9950X3D2/.test(text);
    const zen5 = /RYZEN\s?\d\s?(?:PRO\s?)?9\d{3}/.test(text);
    return newest || (zen5 && /^[ABX]6\d0E?$/.test(chipset)) ? finding("note") : null;
  }

  const gen = intelCore(cpu)?.gen;
  if (socket === "LGA1151") {
    const arch = specText(cpu, "microarchitecture");
    const old = gen ? gen < 8 : /Skylake|Kaby/i.test(arch) ? true : /Coffee/i.test(arch) ? false : null;
    if (old === null || !/^[BHQZ][123]\d\d$/.test(chipset)) return null;
    return old === (chipset[1] === "3") ? finding("err") : null;
  }
  if (socket === "LGA1200" && gen === 11) {
    // Gigabyte's V2 and V3 boards of these names carry a newer chipset.
    if (/^(H410|B460)$/.test(chipset)) return /\bV[23]\b/.test(titleOf(board)) ? null : finding("err");
    return /^[HWZ]4[79]0$/.test(chipset) ? finding("note") : null;
  }
  if (socket === "LGA1700" && gen && gen > 12 && /^[BHWZ]6\d0$/.test(chipset)) return finding("note");
  if (socket === "LGA1851" && /\bPLUS\b/.test(text)) return finding("note");
  if (socket === "STR5" && chipset === "WRX90" && !/\bPRO\b|\d{4}WX/.test(text)) return finding("err");
  if (socket === "LGA4677") {
    const workstation = /XEON W\d/.test(text);
    if ((chipset === "W790" && !workstation) || (chipset === "C741" && workstation)) return finding("err");
  }
  return null;
}

/** The only memory a CPU of this socket takes, on any board. LGA1700 takes both. */
const SOCKET_MEMORY: Record<string, string> = {
  AM4: "DDR4", LGA1200: "DDR4", SP3: "DDR4", LGA3647: "DDR4", LGA4189: "DDR4",
  AM5: "DDR5", LGA1851: "DDR5", STR5: "DDR5", SP5: "DDR5", LGA4677: "DDR5", LGA4710: "DDR5",
};

function memoryTypeForCpu(cpu: Product): string | null {
  return SOCKET_MEMORY[cpuSocketsForProduct(cpu)[0]] ?? null;
}

/** Laptop-size (SO-DIMM) boards; null for thin boards, which come both ways. */
function takesSodimm(board: Product): boolean | null {
  if (/SO-?DIMM/i.test(JSON.stringify(board.specs?.memory_speeds ?? ""))) return true;
  if (/\bBD\d{3}I\b/.test(titleOf(board))) return true;
  return /\bTHIN\b|\bAIO\b|\bH\d10T/.test(titleOf(board)) ? null : false;
}

const UNBUFFERED_ONLY = new Set([
  "AM4", "AM5", "LGA1150", "LGA1151", "LGA1155", "LGA1156", "LGA1200", "LGA1700", "LGA1851",
]);
const REGISTERED_ONLY = new Set(["STR5", "SP3", "SP5", "LGA3647", "LGA4189", "LGA4677", "LGA4710"]);

/** The kind of memory the board needs when the kit is the other kind. */
function registeredConflict(memory: Product, board: Product): "registered" | "unbuffered" | null {
  const registered = memory.specs?.registered;
  const socket = motherboardSocketsForProduct(board)[0] ?? "";
  if (registered === true && UNBUFFERED_ONLY.has(socket)) return "unbuffered";
  if (registered === false && REGISTERED_ONLY.has(socket)) return "registered";
  return null;
}

/** False when the CPU surely has no graphics; null when we can't tell. */
function hasGraphics(cpu: Product): boolean | null {
  const listed = specText(cpu, "integrated_graphics");
  if (listed) return !/^(no|none|false)$/i.test(listed);
  if (intelCore(cpu) || /CORE ULTRA/.test(titleOf(cpu))) return !/\d(K|S)?F\b/.test(titleOf(cpu));
  const am4 = titleOf(cpu).match(/RYZEN\s?\d\s?(?:PRO\s?)?[1-5]\d{3}([A-Z]*)/);
  return am4 ? am4[1].startsWith("G") : null;
}

function isM2(drive: Product): boolean {
  return /^M\.2/i.test(specText(drive, "form_factor"));
}

function isSata(drive: Product): boolean {
  return /SATA|SERIAL ATA/i.test(specText(drive, "interface"));
}

function boardM2Slots(board: Product): number | null {
  const value = board.specs?.m2_slots;
  const match = String(Array.isArray(value) ? value[0] ?? "" : value ?? "").match(/^\d+/);
  return match ? Number(match[0]) : null;
}

function storageFindings(drives: Product[], board?: Product, case_?: Product, psu?: Product): CompatIssue[] {
  const out: CompatIssue[] = [];
  const m2 = drives.filter(isM2);
  const sata = drives.filter((p) => !isM2(p) && isSata(p));
  if (board) {
    const slots = boardM2Slots(board);
    const ports = numSpec(board, ["sata_ports"]);
    if (slots !== null && m2.length > slots) out.push({ level: "err", code: "m2Slots", params: { drives: m2.length, slots } });
    if (ports !== null && sata.length > ports) out.push({ level: "err", code: "sataPorts", params: { drives: sata.length, ports } });
    if (m2.some(isSata)) out.push({ level: "warn", code: "m2Sata", params: {} });
  }
  if (drives.some((p) => /\b(SAS|U\.[23]|IDE)\b/i.test(`${specText(p, "interface")} ${p.name}`))) {
    out.push({ level: "warn", code: "driveInterface", params: {} });
  }
  const plugs = psu ? numSpec(psu, ["sata_connectors"]) : null;
  if (plugs !== null && sata.length > plugs) out.push({ level: "warn", code: "psuSata", params: { drives: sata.length, plugs } });
  const bays = case_ ? numSpec(case_, ["drive_bays_35"]) : null;
  const large = drives.filter((p) => /3\.5/.test(specText(p, "form_factor"))).length;
  if (bays !== null && large > bays) out.push({ level: "warn", code: "driveBays", params: { drives: large, bays } });
  // A 2.5" drive can also sit in a free 3.5" bay.
  const smallBays = case_ ? numSpec(case_, ["drive_bays_25"]) : null;
  const small = drives.filter((p) => /2\.5/.test(specText(p, "form_factor"))).length;
  if (bays !== null && smallBays !== null) {
    const room = smallBays + Math.max(0, bays - large);
    if (small > room) out.push({ level: "warn", code: "driveBays25", params: { drives: small, bays: room } });
  }
  return out;
}

/** Full-load watts of an Intel 12th to 14th gen chip that needs a strong cooler: K models and the big i7 and i9. */
function hotCpuWatts(cpu: Product): number | null {
  const core = intelCore(cpu);
  const watts = cpuPower(cpu);
  if (!core || watts === null || core.gen < 12 || core.gen > 14) return null;
  return core.suffix.startsWith("K") || watts >= 180 ? watts : null;
}

/** Plugs a card needs. An 8-pin plug carries 150 W and the slot 75 W, whatever the sheet says. */
function gpuPlugs(gpu: Product): { sixteen: boolean; eight: number } {
  const value = gpu.specs?.external_power;
  const text = (Array.isArray(value) ? value.join(" ") : String(value ?? "")).toLowerCase();
  if (/16[\s-]?pin/.test(text)) return { sixteen: true, eight: 0 };
  const listed = text.match(/(\d+)\s*x\s*8[\s-]?pin/);
  if (!listed) return { sixteen: false, eight: 0 };
  return { sixteen: false, eight: Math.max(Number(listed[1]), Math.ceil(((gpuPower(gpu) ?? 0) - 75) / 150)) };
}

function plugFinding(cards: Product[], psu: Product): CompatIssue | null {
  const sixteen = numSpec(psu, ["pcie16_connectors"]);
  // "8-pin" and "6+2-pin" columns count the same plugs.
  const listed = [numSpec(psu, ["pcie8_connectors"]), numSpec(psu, ["pcie62_connectors"])].filter((n) => n !== null);
  const eight = listed.length ? Math.max(...listed) : null;
  const plugs = cards.map(gpuPlugs);
  if (sixteen === 0 && plugs.some((p) => p.sixteen)) return { level: "note", code: "gpuAdapter", params: {} };
  // An RTX 40 or 50 sheet may count the plugs of the bundled adapter, which a
  // 16-pin cable replaces. Each such cable feeds one card; older cards have real 8-pin sockets.
  const adapters = cards
    .map((card, i) => (/GEFORCE RTX [45]0\d0/i.test(specText(card, "chipset")) ? plugs[i].eight : 0))
    .sort((a, b) => b - a)
    .slice(0, Math.max(0, (sixteen ?? 0) - plugs.filter((p) => p.sixteen).length));
  const need = [...plugs.map((p) => p.eight), ...adapters.map((n) => -n)].reduce((sum, n) => sum + n, 0);
  if (eight !== null && need > eight) return { level: "warn", code: "gpuPlugs", params: { need, have: eight } };
  return null;
}

/**
 * The supply's size against the sizes the case lists. When the case lists none,
 * a guess: an ATX supply in a tiny case, or a server supply in a desktop one.
 */
function psuSizeFinding(psu: Product, case_: Product): CompatIssue | null {
  const type = specText(psu, "type");
  const value = case_.specs?.psu_support;
  const listed = Array.isArray(value) ? value.map(String) : [];
  if (type && listed.length > 0) {
    if (listed.includes(type)) return null;
    // An SFX supply sits in an ATX bay on a bracket.
    const bracket = /^SFX/.test(type) && listed.includes("ATX");
    return { level: bracket ? "note" : "err", code: "psuFit", params: { type, sizes: listed.join(" / ") } };
  }
  if (/^(1U|2U|Flex ATX)$/i.test(type)) {
    return /^\dU$/i.test(specText(case_, "type")) ? null : { level: "warn", code: "psuSize", params: { type } };
  }
  const sizes = listedBoardSizes(case_.specs?.mb_form_factors);
  const volume = numSpec(case_, ["volume_l"]);
  const tiny = sizes.length > 0 && sizes.every((size) => /ITX|DTX/.test(size)) &&
    (volume !== null ? volume < 21 : /SFF|Mini ITX/i.test(specText(case_, "type")));
  return type === "ATX" && tiny ? { level: "warn", code: "psuSize", params: { type } } : null;
}

/** Boards with the connectors on the back need cutouts in the case tray. */
function needsRearCutouts(board: Product, case_: Product): boolean {
  if (!/\bBTF\b|AORUS STEALTH|PROJECT ZERO/.test(titleOf(board))) return false;
  const text = `${titleOf(case_)} ${JSON.stringify(case_.specs?.mb_form_factors ?? "")}`;
  return !/\bBTF\b|STEALTH|\bPZ\b|PROJECT ZERO|BACK-?CONNECT/i.test(text);
}

function sumSpec(products: Product[], key: string): number {
  return products.reduce((sum, p) => sum + (numSpec(p, [key]) ?? 0), 0);
}

export function checkCompatibility(
  parts: Record<string, Product>,
  estWatts: number,
  selections: readonly Selection[] = []
): CompatIssue[] {
  const issues: CompatIssue[] = [];
  const add = (
    level: CompatLevel,
    code: CompatCode,
    params: CompatIssue["params"] = {}
  ): void => {
    issues.push({ level, code, params });
  };

  const { cpu, motherboard, memory, cooler, psu, gpu } = parts;
  const case_ = parts.case;

  if (cpu && motherboard && hasBuiltInCpu(motherboard)) {
    add("err", "boardCpu");
  } else if (cpu && motherboard) {
    const cpuSockets = cpuSocketsForProduct(cpu);
    const boardSockets = motherboardSocketsForProduct(motherboard);
    if (
      cpuSockets.length > 0 &&
      boardSockets.length > 0 &&
      !hasCommonValue(cpuSockets, boardSockets)
    ) {
      add("err", "socket", { cpu: cpuSockets.join("/"), board: boardSockets.join("/") });
    } else {
      const finding = cpuChipsetFinding(cpu, motherboard);
      if (finding) issues.push(finding);
    }
  }

  const kits = selected(selections, "memory", memory);
  if (motherboard) {
    const max = boardMemoryMaxGb(motherboard);
    const slots = numSpec(motherboard, ["memory_slots"]);
    if (max !== null && sumSpec(kits, "total_gb") > max) add("err", "memoryMax");
    // A kit that doesn't say how many modules it has is one at least.
    const modules = kits.reduce((sum, p) => sum + (memoryModules(p) ?? 1), 0);
    if (slots !== null && modules > slots) add("err", "memorySlots");
  }
  // With a board picked, the board's own memory type decides.
  const cpuMemory = cpu && !motherboard ? memoryTypeForCpu(cpu) : null;
  const wrongKit = cpuMemory && kits.map(memoryTypeForProduct).find((type) => type && type !== cpuMemory);
  if (wrongKit) add("err", "memoryCpu", { memory: wrongKit, cpu: cpuMemory });
  for (const memory of kits) {
    if (!motherboard) break;
    const boardMemory = memoryTypeForProduct(motherboard);
    const memMemory = memoryTypeForProduct(memory);
    if (boardMemory && memMemory && boardMemory !== memMemory) {
      add("err", "memoryType", { memory: memMemory, board: boardMemory });
    }
    if (!memorySpeedFitsBoard(memory, motherboard)) {
      add("warn", "memorySpeed", { speed: numSpec(memory, ["speed_mhz"]), max: boardMaxSpeed(motherboard) });
    }
    const sodimm = takesSodimm(motherboard);
    const small = /SO-?DIMM/i.test(specText(memory, "form_factor"));
    const known = small || /DIMM/i.test(specText(memory, "form_factor"));
    if (known && sodimm !== null && small !== sodimm) add("err", "memoryForm", { form: small ? "SO-DIMM" : "DIMM" });
    const needs = registeredConflict(memory, motherboard);
    if (needs) add("err", "memoryRegistered", { needs });
  }

  issues.push(...storageFindings(selected(selections, "storage", parts.storage), motherboard, case_, psu));

  const cards = selected(selections, "gpu", gpu);
  const x16 = motherboard ? numSpec(motherboard, ["pcie_x16_slots"]) : null;
  const inX16 = cards.filter((card) => !/THUNDERBOLT|X1$/i.test(specText(card, "interface"))).length;
  if (x16 !== null && inX16 > x16) add("warn", "gpuSlots", { cards: inX16, slots: x16 });
  if (case_ && cards.some((card) => !gpuFitsCase(card, case_))) add("err", "gpuLength");

  if (motherboard && case_ && !boardFitsCase(motherboard, case_)) {
    add("err", "boardForm", { form: boardFormFactor(motherboard) });
  }
  if (motherboard && case_ && needsRearCutouts(motherboard, case_)) add("warn", "rearConnectors");

  if (cooler && case_) {
    if (!coolerFitsCase(cooler, case_)) {
      add("err", "coolerHeight", {
        height: numSpec(cooler, ["height_mm"]),
        max: numSpec(case_, ["max_cooler_height_mm"]),
      });
    }
    if (!aioFitsCase(cooler, case_)) {
      add("warn", "radiator", { size: numSpec(cooler, ["radiator_size_mm"]) });
    }
  }

  const hot = cpu ? hotCpuWatts(cpu) : null;
  if (hot !== null) add("note", "runsHot", { watts: hot });

  if (cpu && cooler) {
    const cpuSockets = cpuSocketsForProduct(cpu);
    const coolerSockets = coolerSocketsForProduct(cooler);
    if (
      cpuSockets.length > 0 &&
      coolerSockets.length > 0 &&
      !hasCommonValue(cpuSockets, coolerSockets)
    ) {
      add("warn", "coolerSocket", { cpu: cpuSockets.join("/") });
    }
    const rated = numSpec(cooler, ["tdp_w"]);
    const heat = numSpec(cpu, ["tdp_w"]);
    if (rated !== null && heat !== null && rated < heat) add("warn", "coolerPower", { rated, heat });
  }

  // Only once the build looks finished, so a half-picked one isn't nagged.
  if (cpu && motherboard && psu && kits.length > 0) {
    if (cards.length === 0 && hasGraphics(cpu) === false) add("warn", "noDisplay");
    if (!cooler && cpu.specs?.includes_cooler === false) add("warn", "noCooler");
  }

  if (psu) {
    for (const [slot, part] of [["cpu", cpu], ...cards.map((card) => ["gpu", card])] as Array<[string, Product | undefined]>) {
      if (part && partPower(slot, part) === null) add("warn", "powerUnknown", { part: part.name });
    }
    const plugs = plugFinding(cards, psu);
    if (plugs) issues.push(plugs);
    const size = case_ && psuSizeFinding(psu, case_);
    if (size) issues.push(size);
  }

  if (psu && estWatts > 0) {
    const capacity = numSpec(psu, ["wattage_w"]);
    if (capacity !== null && capacity < estWatts) {
      add("err", "psuLow", { capacity, watts: estWatts });
    } else if (capacity !== null && capacity < estWatts * 1.2) {
      // Headroom note, not an error: transient GPU spikes go well above TDP.
      add("warn", "psuHeadroom", { capacity, watts: estWatts });
    }
  }

  for (const gpu of cards) {
    if (!psu || psuMeetsGpuRecommendation(psu, gpu)) continue;
    add("warn", "psuGpu", {
      capacity: numSpec(psu, ["wattage_w"]),
      recommended: numSpec(gpu, ["recommended_psu_w"]),
    });
  }

  return issues;
}

/*
============================================================================
Implied filter values for already-selected build parts.

When the compatibility filter is on and e.g. an AM5 CPU is picked, opening
the motherboard list should pre-select the AM5 socket option and lock the
rest. This maps a target slot to the attribute tokens the current build
implies for it (socket tokens like AM5, memory types like DDR5).
============================================================================
*/

export function impliedFilterValues(
  slotId: string,
  parts: Record<string, Product>
): Record<string, string[]> {
  if (slotId === "motherboard" && parts.cpu) {
    const tokens = cpuSocketsForProduct(parts.cpu);
    if (tokens.length > 0) return { socket: tokens };
  }

  if (slotId === "cpu" && parts.motherboard) {
    const tokens = motherboardSocketsForProduct(parts.motherboard);
    if (tokens.length > 0) return { socket: tokens };
  }

  if (slotId === "memory" && parts.motherboard) {
    const mem = memoryTypeForProduct(parts.motherboard);
    if (mem) return { memory_type: [mem] };
  }
  if (slotId === "memory" && parts.cpu && !parts.motherboard) {
    const mem = memoryTypeForCpu(parts.cpu);
    if (mem) return { memory_type: [mem] };
  }

  if (slotId === "cooler" && parts.cpu) {
    const tokens = cpuSocketsForProduct(parts.cpu);
    if (tokens.length > 0) return { socket: tokens };
  }

  return {};
}

/** True when an option value matches one of the implied tokens. */
export function optionMatchesTokens(value: unknown, tokens: unknown[]): boolean {
  const compact = upperCompact(value);
  if (!compact) return false;
  return tokens.some((token) => {
    const t = upperCompact(token);
    return t.length >= 3 && (compact.includes(t) || t.includes(compact));
  });
}

/*
============================================================================
Picker compatibility filtering.

This is used by the category page when opened from the builder.
It filters products based on the currently selected build parts.
============================================================================
*/

/** Findings that hide a part from the picker. The rest are for the builder to explain. */
const HIDING_CODES: Record<string, CompatCode[]> = {
  cpu: ["socket", "chipset", "boardCpu", "coolerSocket", "memoryCpu"],
  motherboard: ["socket", "chipset", "boardCpu", "memoryType", "memoryMax", "memorySlots", "memoryForm", "memoryRegistered", "boardForm"],
  memory: ["memoryCpu", "memoryType", "memoryMax", "memorySlots", "memoryForm", "memoryRegistered"],
  cooler: ["coolerSocket", "coolerHeight", "radiator"],
  gpu: ["gpuLength"],
  case: ["gpuLength", "boardForm", "coolerHeight", "radiator", "psuFit"],
  psu: ["psuLow", "psuFit"],
};

/** The same rules the builder shows, run on the build with this part put in. */
export function isProductCompatibleWithBuild(
  product: Product,
  slotId: string,
  parts: Record<string, Product>,
  items: readonly Selection[] = []
): boolean {
  const hiding = HIDING_CODES[slotId];
  if (!hiding) return true;
  const current: readonly Selection[] = items.length
    ? items
    : Object.entries(parts).map(([slot, part]) => ({ slotId: slot, product: part }));
  // Memory adds to the kits already picked; any other part takes the slot's place.
  const selections = current.filter((item) => item.slotId !== slotId || slotId === "memory");
  const watts = slotId === "psu"
    ? selections.reduce((sum, item) => sum + knownPartWattage(item.slotId, item.product), 0)
    : 0;
  return !checkCompatibility(
    { ...parts, [slotId]: product },
    watts,
    [...selections, { slotId, product }]
  ).some((issue) => issue.level !== "note" && hiding.includes(issue.code));
}
