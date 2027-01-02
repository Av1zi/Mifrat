import { describe, expect, it } from "vitest";
import {
  canConfirmFit,
  checkCompatibility,
  impliedFilterValues,
  inferCpuSockets,
  isProductCompatibleWithBuild,
  knownPartWattage,
  numSpec,
  optionMatchesTokens,
  slotForCategory,
} from "../src/build";
import { product } from "./fixtures";

const codes = (parts: Parameters<typeof checkCompatibility>[0], watts = 0) =>
  checkCompatibility(parts, watts).map((i) => i.code);

describe("slotForCategory / numSpec", () => {
  it("maps categories onto builder slots", () => {
    expect(slotForCategory("cpu_cooler")?.id).toBe("cooler");
    expect(slotForCategory("case_fan")?.id).toBe("extras");
    expect(slotForCategory("nope")).toBeNull();
  });

  it("reads the first finite numeric spec and ignores strings/null", () => {
    const p = product("a", "A", { tdp_w: null, wattage_w: 65, x: "7" });
    expect(numSpec(p, ["tdp_w", "wattage_w"])).toBe(65);
    expect(numSpec(p, ["x"])).toBeNull();
    expect(numSpec(p, ["missing"])).toBeNull();
  });
});

describe("socket compatibility", () => {
  const am5Cpu = product("c", "AMD Ryzen 7 9800X3D", { socket: "AM5" });
  const am5Board = product("b", "ASUS PRIME B650-PLUS", { socket: "AM5" });
  const lgaBoard = product("b2", "MSI PRO B760-P", { socket: "LGA1700" });

  it("accepts matching sockets", () => {
    expect(isProductCompatibleWithBuild(am5Cpu, "cpu", { motherboard: am5Board })).toBe(true);
    expect(codes({ cpu: am5Cpu, motherboard: am5Board })).not.toContain("socket");
  });

  it("errors on mismatched sockets", () => {
    expect(isProductCompatibleWithBuild(am5Cpu, "cpu", { motherboard: lgaBoard })).toBe(false);
    const issues = checkCompatibility({ cpu: am5Cpu, motherboard: lgaBoard }, 0);
    expect(issues).toHaveLength(1);
    expect(issues[0]).toMatchObject({
      level: "err",
      code: "socket",
      params: { cpu: "AM5", board: "LGA1700" },
    });
  });

  it("infers the CPU socket from the name when specs are empty", () => {
    const ryzen = product("c", "AMD Ryzen 5 5600X Tray");
    const core = product("c2", "Intel Core i5-13400");
    expect(codes({ cpu: ryzen, motherboard: am5Board })).toContain("socket");
    expect(codes({ cpu: core, motherboard: lgaBoard })).toEqual([]);
  });

  it.each([
    ["AMD Ryzen Threadripper PRO 9995WX", "STR5"],
    ["AMD Ryzen Threadripper 7980X", "STR5"],
    ["AMD Ryzen Threadripper PRO 5995WX", "SWRX8"],
    ["AMD Ryzen Threadripper PRO 3995WX", "SWRX8"],
    ["AMD Ryzen Threadripper 3970X", "STRX4"],
    ["AMD Ryzen Threadripper 2990WX", "TR4"],
    ["AMD Ryzen 5 PRO 5650G", "AM4"],
    ["AMD Ryzen 7 8700G", "AM5"],
    ["Intel Core Ultra 7 265K", "LGA1851"],
    ["Intel Core i5-13600K", "LGA1700"],
    ["Intel Core i7-10700K", "LGA1200"],
    ["Intel Core i7-8700K", "LGA1151"],
  ])("knows the socket of %s from its model number", (name, socket) => {
    expect(inferCpuSockets(product("c", name, {}))).toEqual([socket]);
  });

  it.each([
    "Intel Core i9-10900X",
    "Intel Core i7-7820X",
    "Intel Core i7-6800K",
    "Intel Core Ultra 9 485K",
    "AMD Ryzen Threadripper",
  ])("leaves the socket of %s unknown instead of guessing", (name) => {
    expect(inferCpuSockets(product("c", name, {}))).toEqual([]);
  });

  it("infers the board socket from the chipset when no socket spec exists", () => {
    const board = product("b", "Gigabyte B550 AORUS ELITE");
    expect(codes({ cpu: am5Cpu, motherboard: board })).toContain("socket");
  });

  it("stays silent when either side is unknown", () => {
    const unknownCpu = product("c", "Mystery chip");
    expect(codes({ cpu: unknownCpu, motherboard: am5Board })).toEqual([]);
  });

  it("supports the 115X family and checks the selected cooler when picking CPUs", () => {
    const cooler = product("k", "Cooler", { sockets: ["LGA115X", "AM4"] });
    const cpu = product("i", "Intel", { socket: "LGA1151" });
    expect(codes({ cpu, cooler })).toEqual([]);
    expect(isProductCompatibleWithBuild(cpu, "cpu", { cooler })).toBe(true);
    expect(isProductCompatibleWithBuild(am5Cpu, "cpu", { cooler })).toBe(false);
    expect(isProductCompatibleWithBuild(cooler, "cooler", { cpu: am5Cpu })).toBe(false);
    expect(isProductCompatibleWithBuild(cooler, "cooler", { cpu })).toBe(true);
  });

  it("warns when the cooler lists sockets that exclude the CPU", () => {
    const cooler = product("k", "Cooler X", { sockets: ["LGA1700", "LGA1200"] });
    const issues = checkCompatibility({ cpu: am5Cpu, cooler }, 0);
    expect(issues).toEqual([{ level: "warn", code: "coolerSocket", params: { cpu: "AM5" } }]);
  });
});

describe("complete selections", () => {
  const motherboard = product("b", "board", {
    socket: "LGA1700",
    memory_type: "DDR4",
    memory_max_gb: 32,
    memory_slots: 2,
  });
  it.each(["LGA3647", "LGA4189", "LGA4677", "LGA4710", "sWRX8"])(
    "rejects %s on LGA1700",
    (socket) => {
      const cpu = product("c", "cpu", { socket });
      expect(codes({ cpu, motherboard })).toContain("socket");
      expect(isProductCompatibleWithBuild(motherboard, "motherboard", { cpu })).toBe(false);
    }
  );
  it("matches DDR4 and rejects DDR5 on the board in both picker orders", () => {
    const ddr4 = product("a", "ddr4", { memory_type: "DDR4", total_gb: 16, module_count: 1 });
    const ddr5 = product("ram5", "ddr5", { memory_type: "DDR5", total_gb: 16, module_count: 1 });
    const boardItem = { slotId: "motherboard", product: motherboard };
    const ddr4Item = { slotId: "memory", product: ddr4 };
    const ddr5Item = { slotId: "memory", product: ddr5 };
    expect(isProductCompatibleWithBuild(ddr4, "memory", { motherboard }, [boardItem])).toBe(true);
    expect(
      isProductCompatibleWithBuild(motherboard, "motherboard", { memory: ddr4 }, [ddr4Item])
    ).toBe(true);
    expect(checkCompatibility({ motherboard, memory: ddr4 }, 0, [boardItem, ddr4Item])).toEqual([]);
    expect(isProductCompatibleWithBuild(ddr5, "memory", { motherboard }, [boardItem])).toBe(false);
    expect(
      isProductCompatibleWithBuild(motherboard, "motherboard", { memory: ddr5 }, [ddr5Item])
    ).toBe(false);
    expect(
      checkCompatibility({ motherboard, memory: ddr5 }, 0, [boardItem, ddr5Item])
    ).toContainEqual({
      level: "err",
      code: "memoryType",
      params: { memory: "DDR5", board: "DDR4" },
    });
  });
  it("checks every kit, combined capacity and module count", () => {
    const memory = product("a", "first", { memory_type: "DDR4", total_gb: 32, module_count: 2 });
    const other = product("b", "second", { memory_type: "DDR5", total_gb: 8, module_count: 1 });
    const items = [memory, other].map((product) => ({ slotId: "memory", product }));
    expect(checkCompatibility({ motherboard, memory }, 0, items).map((i) => i.code)).toEqual(
      expect.arrayContaining(["memoryType", "memoryMax", "memorySlots"])
    );
    expect(
      isProductCompatibleWithBuild(memory, "memory", { motherboard, memory }, items.slice(0, 1))
    ).toBe(false);
  });
  it("accepts a GPU at the clearance limit and rejects one millimetre over in either order", () => {
    const enclosure = product("clearance-case", "Clearance case", { max_gpu_length_mm: 300 });
    const exact = product("clearance-exact", "Exact GPU", { length_mm: 300 });
    const tooLong = product("clearance-tooLong", "Long GPU", { length_mm: 301 });
    expect(isProductCompatibleWithBuild(enclosure, "case", { gpu: exact })).toBe(true);
    expect(isProductCompatibleWithBuild(exact, "gpu", { case: enclosure })).toBe(true);
    expect(
      checkCompatibility({ case: enclosure, gpu: exact }, 0).some((issue) => issue.level === "err")
    ).toBe(false);
    expect(isProductCompatibleWithBuild(enclosure, "case", { gpu: tooLong })).toBe(false);
    expect(isProductCompatibleWithBuild(tooLong, "gpu", { case: enclosure })).toBe(false);
    expect(
      checkCompatibility({ case: enclosure, gpu: tooLong }, 0).some(
        (issue) => issue.level === "err" && issue.code === "gpuLength"
      )
    ).toBe(true);
  });
  it("checks the second GPU and withholds clearance claims when dimensions are missing", () => {
    const enclosure = product("case", "case", { max_gpu_length_mm: 300 });
    const gpu = product("first", "first", { length_mm: 250 });
    const cards = [gpu, product("second", "second", { length_mm: 310 })];
    const items = cards.map((product) => ({ slotId: "gpu", product }));
    expect(checkCompatibility({ gpu, case: enclosure }, 0, items).map((i) => i.code)).toContain(
      "gpuLength"
    );
    expect(isProductCompatibleWithBuild(enclosure, "case", { gpu }, items)).toBe(false);
    expect(
      canConfirmFit(
        "gpuLength",
        { case: enclosure },
        new Map([["gpu", [gpu, product("missing", "missing")]]])
      )
    ).toBe(false);
  });
  it("does not count a cooler's TDP rating as electrical draw", () => {
    expect(knownPartWattage("cooler", product("fan", "fan", { tdp_w: 250 }))).toBe(5);
  });
});

describe("memory compatibility", () => {
  const ddr5Board = product("b", "Board", { memory_type: "DDR5" });

  it("errors on a DDR generation mismatch", () => {
    const ddr4 = product("m", "Corsair DDR4 3200", { memory_type: "DDR4" });
    const issues = checkCompatibility({ motherboard: ddr5Board, memory: ddr4 }, 0);
    expect(issues[0]).toMatchObject({
      level: "err",
      code: "memoryType",
      params: { memory: "DDR4", board: "DDR5" },
    });
  });

  it("falls back to the title when the spec is missing", () => {
    const ddr4 = product("m", "Kingston Fury 32GB DDR4 3200");
    expect(codes({ motherboard: ddr5Board, memory: ddr4 })).toContain("memoryType");
  });

  it("accepts the same generation", () => {
    const ddr5 = product("m", "Kit", { memory_type: "DDR5" });
    expect(codes({ motherboard: ddr5Board, memory: ddr5 })).toEqual([]);
  });

  it("errors when the kit exceeds the board's max capacity", () => {
    const board = product("b", "B", { memory_type: "DDR5", memory_max_gb: 64 });
    const kit = product("m", "Kit", { memory_type: "DDR5", total_gb: 128 });
    expect(codes({ motherboard: board, memory: kit })).toEqual(["memoryMax"]);
  });

  it("warns when the kit is faster than any speed the board lists", () => {
    const board = product("b", "B", {
      memory_type: "DDR5",
      memory_speeds: ["4800", "6000 MHz"],
    });
    const kit = product("m", "Kit", { memory_type: "DDR5", speed_mhz: 7200 });
    const issues = checkCompatibility({ motherboard: board, memory: kit }, 0);
    expect(issues).toEqual([
      { level: "warn", code: "memorySpeed", params: { speed: 7200, max: 6000 } },
    ]);
    expect(isProductCompatibleWithBuild(kit, "memory", { motherboard: board })).toBe(true);
  });
});

describe("case fit: form factor, GPU length, cooler height, radiator", () => {
  it("errors when the board form factor is not supported by the case", () => {
    const board = product("b", "B", { form_factor: "E-ATX" });
    const case_ = product("c", "Case", {
      mb_form_factors: ["ATX", "Micro-ATX", "Mini-ITX"],
    });
    const issues = checkCompatibility({ motherboard: board, case: case_ }, 0);
    expect(issues).toEqual([{ level: "err", code: "boardForm", params: { form: "E-ATX" } }]);
  });

  it("normalises form-factor spellings (mATX == Micro-ATX)", () => {
    const board = product("b", "B", { form_factor: "mATX" });
    const case_ = product("c", "Case", { mb_form_factors: ["Micro-ATX"] });
    expect(codes({ motherboard: board, case: case_ })).toEqual([]);
  });

  it("errors on a GPU longer than the case allows, and passes at the limit", () => {
    const case_ = product("c", "Case", { max_gpu_length_mm: 330 });
    const long = product("g", "G", { length_mm: 340 });
    const exact = product("g", "G", { length_mm: 330 });
    expect(codes({ gpu: long, case: case_ })).toEqual(["gpuLength"]);
    expect(codes({ gpu: exact, case: case_ })).toEqual([]);
  });

  it("errors on a cooler taller than the case clearance", () => {
    const case_ = product("c", "Case", { max_cooler_height_mm: 160 });
    const tall = product("k", "Tower", { height_mm: 165 });
    expect(checkCompatibility({ cooler: tall, case: case_ }, 0)).toEqual([
      { level: "err", code: "coolerHeight", params: { height: 165, max: 160 } },
    ]);
    const exact = product("k", "Tower", { height_mm: 160 });
    expect(codes({ cooler: exact, case: case_ })).toEqual([]);
  });

  it("warns on any radiator when the shop says the case takes none", () => {
    const none = product("c", "Case", { radiator_support: { None: 1 } });
    const aio = product("k", "AIO", { radiator_size_mm: 240 });
    const air = product("k", "Tower", { height_mm: 120 });
    expect(codes({ case: none, cooler: aio })).toEqual(["radiator"]);
    expect(codes({ case: none, cooler: air })).toEqual([]);
  });

  it("warns when the AIO radiator is larger than every size the case lists", () => {
    const case_ = product("c", "Case", {
      radiator_support: { "240 mm": 1, "280 mm": 1 },
    });
    const aio360 = product("k", "AIO", { radiator_size_mm: 360 });
    const aio240 = product("k", "AIO", { radiator_size_mm: 240 });
    expect(checkCompatibility({ cooler: aio360, case: case_ }, 0)).toEqual([
      { level: "warn", code: "radiator", params: { size: 360 } },
    ]);
    expect(codes({ cooler: aio240, case: case_ })).toEqual([]);
  });

  it("does not guess when sizes are unknown", () => {
    const parts = {
      case: product("c", "Case"),
      gpu: product("g", "G", { length_mm: 999 }),
      cooler: product("k", "K", { height_mm: 999, radiator_size_mm: 999 }),
      motherboard: product("b", "B", { form_factor: "E-ATX" }),
    };
    expect(codes(parts)).toEqual([]);
  });
});

describe("PSU headroom", () => {
  it("errors when the supply is below the estimated draw", () => {
    const psu = product("p", "PSU", { wattage_w: 450 });
    expect(checkCompatibility({ psu }, 500)).toEqual([
      { level: "err", code: "psuLow", params: { capacity: 450, watts: 500 } },
    ]);
  });

  it("warns inside the 20% headroom band, and is clean above it", () => {
    const psu = product("p", "PSU", { wattage_w: 550 });
    expect(codes({ psu }, 500)).toEqual(["psuHeadroom"]);
    expect(codes({ psu }, 458)).toEqual([]); // 458 * 1.2 = 549.6 <= 550
    expect(codes({ psu }, 459)).toEqual(["psuHeadroom"]);
  });

  it("is silent without an estimate or a rated capacity", () => {
    expect(codes({ psu: product("p", "PSU", { wattage_w: 100 }) }, 0)).toEqual([]);
    expect(codes({ psu: product("p", "PSU") }, 800)).toEqual([]);
  });

  it("warns when the GPU's recommended PSU exceeds the supply", () => {
    const psu = product("p", "PSU", { wattage_w: 650 });
    const gpu = product("g", "G", { recommended_psu_w: 750, tdp_w: 300 });
    expect(checkCompatibility({ psu, gpu }, 0)).toEqual([
      {
        level: "warn",
        code: "psuGpu",
        params: { capacity: 650, recommended: 750 },
      },
    ]);
  });
});

describe("knownPartWattage", () => {
  it("rounds TDP, ignores PSUs and counts a memory module", () => {
    expect(knownPartWattage("cpu", product("c", "C", { tdp_w: 105.4 }))).toBe(105);
    expect(knownPartWattage("gpu", product("g", "G", { tdp_w: 320 }))).toBe(320);
    expect(knownPartWattage("psu", product("p", "P", { wattage_w: 850 }))).toBe(0);
    expect(knownPartWattage("memory", product("m", "M"))).toBe(5);
  });
});

describe("picker filtering and implied filters", () => {
  const am5Cpu = product("c", "Ryzen", { socket: "AM5" });
  const am5Board = product("b1", "B650", { socket: "AM5" });
  const lgaBoard = product("b2", "B760", { socket: "LGA1700" });

  it("filters motherboards by the chosen CPU's socket", () => {
    expect(isProductCompatibleWithBuild(am5Board, "motherboard", { cpu: am5Cpu })).toBe(true);
    expect(isProductCompatibleWithBuild(lgaBoard, "motherboard", { cpu: am5Cpu })).toBe(false);
  });

  it("filters PSUs below the estimated draw", () => {
    const parts = { gpu: product("g", "G", { tdp_w: 400 }) };
    const weak = product("p", "P", { wattage_w: 300 });
    const strong = product("p", "P", { wattage_w: 650 });
    expect(isProductCompatibleWithBuild(weak, "psu", parts)).toBe(false);
    expect(isProductCompatibleWithBuild(strong, "psu", parts)).toBe(true);
  });

  it("filters cases that are too small for the build", () => {
    const parts = { gpu: product("g", "G", { length_mm: 350 }) };
    const small = product("c", "C", { max_gpu_length_mm: 300 });
    const big = product("c", "C", { max_gpu_length_mm: 360 });
    expect(isProductCompatibleWithBuild(small, "case", parts)).toBe(false);
    expect(isProductCompatibleWithBuild(big, "case", parts)).toBe(true);
  });

  it("uses the Sapphire card's 244 mm length for case clearance", () => {
    const parts = {
      gpu: product("11350-04-20G", "Sapphire PULSE Radeon RX 9060 XT", { length_mm: 244 }),
    };
    const tooShort = product("short", "Compact case", { max_gpu_length_mm: 200 });
    const fitsExactly = product("exact", "Case", { max_gpu_length_mm: 244 });
    expect(isProductCompatibleWithBuild(tooShort, "case", parts)).toBe(false);
    expect(isProductCompatibleWithBuild(fitsExactly, "case", parts)).toBe(true);
  });

  it("derives implied filter values from the build", () => {
    expect(impliedFilterValues("motherboard", { cpu: am5Cpu })).toEqual({
      socket: ["AM5"],
    });
    const board = product("b", "B", { memory_type: "DDR5" });
    expect(impliedFilterValues("memory", { motherboard: board })).toEqual({
      memory_type: ["DDR5"],
    });
    expect(impliedFilterValues("gpu", { cpu: am5Cpu })).toEqual({});
  });

  it("matches option values against implied tokens", () => {
    expect(optionMatchesTokens("Socket AM5", ["AM5"])).toBe(true);
    expect(optionMatchesTokens("LGA1700", ["AM5"])).toBe(false);
    expect(optionMatchesTokens("", ["AM5"])).toBe(false);
  });
});
