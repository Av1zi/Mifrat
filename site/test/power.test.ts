import { describe, expect, it } from "vitest";
import {
  canConfirmFit,
  checkCompatibility,
  isProductCompatibleWithBuild,
  knownPartWattage,
} from "../src/build";
import { cpuPower, gpuPower, memoryModules } from "../src/power";
import type { Product, ProductSpecs } from "../src/types";
import { product } from "./fixtures";

const p = (name: string, specs: ProductSpecs = {}) => product(name, name, specs);
const found = (parts: Record<string, Product>, extra: Array<[string, Product]> = [], watts = 0) =>
  checkCompatibility(
    parts,
    watts,
    [...Object.entries(parts), ...extra].map(([slotId, item]) => ({ slotId, product: item }))
  ).map((i) => `${i.level}:${i.code}`);

describe("CPU power is the maker's limit, not the TDP", () => {
  it.each([
    ["Intel Core i9 14900K Tray", 125, 253],
    ["Intel Core i7 14700F Box", 65, 219],
    ["Intel Core i5 14600KF Tray", 125, 181],
    ["Intel Core i5 14400F Tray", 65, 148],
    ["Intel Core i3 14100 Tray", 60, 110],
    ["Intel Core i7 13700K Tray", 125, 253],
    ["Intel Core i9 12900K Tray", 125, 241],
    ["Intel Core i5 12400F Tray", 65, 117],
    ["Intel Core i5 11400F Tray", 65, 154],
    ["Intel Core i7 10700KF Box", 125, 229],
    ["Intel Core i5 10400 Tray", 65, 134],
    ["Intel Core Ultra 9 285K Box", 125, 250],
    ["Intel Core Ultra 9 285 Box", 65, 182],
    ["Intel Core Ultra 5 245KF Tray", 125, 159],
    ["Intel Core Ultra 5 250K PLUS Box", null, 159],
    ["Intel Core Ultra 5 225F Tray", 65, 121],
    ["AMD Ryzen 9 9950X Tray", 170, 230],
    ["AMD Ryzen 9 9950X3D2 Tray", 200, 270],
    ["AMD Ryzen 7 9800X3D Box", 120, 162],
    ["AMD Ryzen 7 7700X Tray", 105, 142],
    ["AMD Ryzen 5 7500F Tray", 65, 88],
    ["AMD Ryzen 5 5600X Box", 65, 76],
    ["AMD Threadripper 7980X Tray", 350, 350],
    ["AMD EPYC 9654", 360, 360],
    ["Intel Core i3 12100 Tray", 60, 89],
    ["Intel Core i5 12600KF Tray", 125, 150],
    ["Intel Core i7 12700F Box", 65, 180],
    ["Intel Core i7 12700KF Tray", 125, 190],
    ["Intel Xeon W3 2535 Tray", 185, 222],
    ["Intel Xeon W7 3465X Tray", 300, 360],
    ["Intel Xeon W7 3565X Tray", 335, 402],
    ["Intel Xeon 674X Tray", 270, 324],
  ])("%s", (name, tdp, watts) => {
    expect(cpuPower(p(name, { tdp_w: tdp }))).toBe(watts);
  });

  it("leaves an unknown CPU without a TDP unknown", () => {
    expect(cpuPower(p("AMD Ryzen 9 1234X"))).toBeNull();
    expect(cpuPower(p("Mystery chip"))).toBeNull();
  });
});

describe("graphics card power", () => {
  it("uses the card's own figure, then its chip's", () => {
    expect(gpuPower(p("card", { chipset: "GeForce RTX 5080", tdp_w: 400 }))).toBe(400);
    expect(gpuPower(p("card", { chipset: "Radeon RX 9060 XT" }))).toBe(160);
    expect(gpuPower(p("card", { chipset: "GeForce RTX 3050", memory_gb: 6 }))).toBe(70);
    expect(gpuPower(p("card", { chipset: "GeForce RTX 3050", memory_gb: 8 }))).toBe(130);
    expect(gpuPower(p("RTX PRO 6000 Max-Q", { chipset: "RTX Pro 6000" }))).toBe(300);
    expect(gpuPower(p("RTX PRO 6000", { chipset: "RTX Pro 6000" }))).toBe(600);
    expect(gpuPower(p("card", { chipset: "Quadro NVS" }))).toBeNull();
  });
});

it("adds up a whole build", () => {
  const parts: Array<[string, Product]> = [
    ["cpu", p("AMD Ryzen 7 9800X3D", { tdp_w: 120 })],
    ["gpu", p("RTX 5080", { tdp_w: 360 })],
    ["motherboard", p("board")],
    ["memory", p("kit", { module_count: 2 })],
    ["storage", p("nvme", { form_factor: "M.2-2280" })],
    ["storage", p("disk", { type: "HDD" })],
    ["cooler", p("aio", { cooler_type: "Water", radiator_size_mm: 360 })],
    ["extras", { ...p("fans", { quantity: 3 }), category: "case_fan" }],
    ["psu", p("psu", { wattage_w: 850 })],
    ["case", p("case")],
  ];
  const sum = parts.reduce((w, [slot, part]) => w + knownPartWattage(slot, part), 0);
  expect(sum).toBe(162 + 360 + 50 + 10 + 8 + 10 + 20 + 9);
});

describe("same socket, wrong chipset", () => {
  const pair = (cpu: string, socket: string, board: string, chipset: string) =>
    found({ cpu: p(cpu, { socket }), motherboard: p(board, { socket, chipset }) });
  it.each([
    ["Intel Core i7 6700 Tray", "LGA1151", "Biostar TB360", "B360", ["err:chipset"]],
    ["Intel Core i7 9700F Tray", "LGA1151", "ARKTEK H110M", "H110", ["err:chipset"]],
    ["Intel Core i7 9700F Tray", "LGA1151", "Biostar TB360", "B360", []],
    ["Intel Core i5 11400 Tray", "LGA1200", "Gigabyte H410M S2H", "H410", ["err:chipset"]],
    ["Intel Core i5 11400 Tray", "LGA1200", "Gigabyte H410M S2H V2", "H410", []],
    ["Intel Core i5 10400 Tray", "LGA1200", "Gigabyte H410M S2H", "H410", []],
    ["Intel Core i5 11400 Tray", "LGA1200", "Gigabyte Z490", "Z490", ["note:bios"]],
    ["AMD Ryzen 3 3200G Tray", "AM4", "MSI B550M", "B550", ["warn:chipset"]],
    ["AMD Ryzen 3 3300X Tray", "AM4", "MSI B550M", "B550", []],
    ["AMD Ryzen 7 5700G Box", "AM4", "MSI B550M", "B550", []],
    ["AMD Ryzen 7 5800X3D Tray", "AM4", "Gigabyte B450M", "B450", ["note:bios"]],
    ["AMD Ryzen 7 9800X3D Box", "AM5", "MSI B650", "B650", ["note:bios"]],
    ["AMD Ryzen 7 9800X3D Box", "AM5", "MSI B850", "B850", []],
    ["AMD Ryzen 7 7800X3D Box", "AM5", "MSI B650", "B650", []],
    ["Intel Core i5 14400F Tray", "LGA1700", "MSI H610M", "H610", ["note:bios"]],
    ["Intel Core i5 14400F Tray", "LGA1700", "MSI B760M", "B760", []],
    ["AMD Threadripper 7980X Tray", "sTR5", "ASRock WRX90", "WRX90", ["err:chipset"]],
    ["AMD Threadripper PRO 7985WX Tray", "sTR5", "ASRock WRX90", "WRX90", []],
    ["AMD Threadripper PRO 7985WX Tray", "sTR5", "ASUS TRX50", "TRX50", []],
  ])("%s on %s %s", (cpu, socket, board, chipset, expected) => {
    expect(pair(cpu, socket, board, chipset)).toEqual(expected);
  });

  it("rejects a CPU for a board with a soldered one", () => {
    const board = p("Minisforum BD790I 7945HX", { socket: "AM5" });
    const cpu = p("AMD Ryzen 7 7700", { socket: "AM5" });
    expect(found({ cpu, motherboard: board })).toEqual(["err:boardCpu"]);
    expect(isProductCompatibleWithBuild(board, "motherboard", { cpu })).toBe(false);
  });
});

describe("memory that matches the DDR type and still does not work", () => {
  const am5 = p("MSI B850", { socket: "AM5", memory_type: "DDR5" });
  const server = p("ASUS TRX50", { socket: "sTR5", memory_type: "DDR5" });
  const kit = (specs: ProductSpecs) =>
    p("kit", { memory_type: "DDR5", form_factor: "DIMM", registered: false, ...specs });
  it("laptop modules", () => {
    const laptop = kit({ form_factor: "SO-DIMM" });
    expect(found({ motherboard: am5, memory: laptop })).toEqual(["err:memoryForm"]);
    expect(isProductCompatibleWithBuild(laptop, "memory", { motherboard: am5 })).toBe(false);
    expect(
      found({ motherboard: p("Minisforum BD895I", { memory_type: "DDR5" }), memory: laptop })
    ).toEqual([]);
  });
  it("server modules, in both directions", () => {
    expect(found({ motherboard: am5, memory: kit({ registered: true }) })).toEqual([
      "err:memoryRegistered",
    ]);
    expect(found({ motherboard: server, memory: kit({}) })).toEqual(["err:memoryRegistered"]);
    expect(found({ motherboard: server, memory: kit({ registered: true }) })).toEqual([]);
    expect(found({ motherboard: am5, memory: kit({ registered: null }) })).toEqual([]);
  });
  it("checks the kit against the CPU while no board is picked", () => {
    const cpu = p("AMD Ryzen 7 9700X", { socket: "AM5" });
    const ddr4 = p("kit", { memory_type: "DDR4" });
    expect(found({ cpu, memory: ddr4 })).toEqual(["err:memoryCpu"]);
    expect(isProductCompatibleWithBuild(ddr4, "memory", { cpu })).toBe(false);
    expect(isProductCompatibleWithBuild(cpu, "cpu", { memory: ddr4 })).toBe(false);
    expect(found({ cpu: p("i5", { socket: "LGA1700" }), memory: ddr4 })).toEqual([]);
  });
  it("does not take a slow standard speed for the board's maximum", () => {
    const board = p("Gigabyte H610M H V3 DDR4", { memory_type: "DDR4", memory_speeds: ["2133"] });
    expect(
      found({ motherboard: board, memory: p("kit", { memory_type: "DDR4", speed_mhz: 3200 }) })
    ).toEqual([]);
  });
});

describe("coolers", () => {
  const cpu = (socket: string, tdp = 65) => p("cpu", { socket, tdp_w: tdp });
  it("treats sockets with the same mounting holes as one", () => {
    const cooler = p("cooler", { sockets: ["LGA1700", "LGA1200"] });
    for (const socket of ["LGA1851", "LGA1700", "LGA1200", "LGA1151"]) {
      expect(found({ cpu: cpu(socket), cooler })).toEqual([]);
    }
    expect(found({ cpu: cpu("AM5"), cooler })).toEqual(["warn:coolerSocket"]);
  });
  it("warns when the cooler is rated below the CPU", () => {
    const small = p("cooler", { sockets: ["AM5"], tdp_w: 65 });
    expect(found({ cpu: cpu("AM5", 120), cooler: small })).toEqual(["warn:coolerPower"]);
    expect(found({ cpu: cpu("AM5", 65), cooler: small })).toEqual([]);
  });
  it("does not put a 140 mm radiator in a 120 mm place", () => {
    const enclosure = p("case", { radiator_support: { "120 mm": 1, "240 mm": 1, "360 mm": 1 } });
    const wide = p("aio", { radiator_size_mm: 280 });
    expect(found({ cooler: wide, case: enclosure })).toEqual(["warn:radiator"]);
    const both = p("case", { radiator_support: { "420 mm": 1 } });
    expect(found({ cooler: wide, case: both })).toEqual([]);
    expect(found({ cooler: p("aio", { radiator_size_mm: 360 }), case: both })).toEqual([]);
    expect(
      canConfirmFit(
        "coolerHeight",
        { cooler: p("aio", { radiator_size_mm: 240 }), case: enclosure },
        new Map()
      )
    ).toBe(true);
  });
});

describe("processors that run hot", () => {
  const notes = (name: string, tdp = 65) =>
    checkCompatibility({ cpu: product("c", name, { socket: "LGA1700", tdp_w: tdp }) }, 0)
      .filter((i) => i.code === "runsHot")
      .map((i) => [i.level, i.params?.watts]);

  it.each([
    ["Intel Core i5 12600KF Tray", 150],
    ["Intel Core i7 12700F Box", 180],
    ["Intel Core i9 12900K Tray", 241],
    ["Intel Core i9 14900K Box", 253],
  ])("%s gets a note, not a warning", (name, watts) => {
    expect(notes(name)).toEqual([["note", watts]]);
  });

  it.each([
    "Intel Core i3 12100 Tray",
    "Intel Core i5 12400F Tray",
    "Intel Core i5 14400F Box",
    "AMD Ryzen 7 9800X3D",
  ])("%s gets none", (name) => {
    expect(notes(name)).toEqual([]);
  });
});

describe("drives", () => {
  const board = p("board", { m2_slots: ["1"], sata_ports: 1 });
  const nvme = p("nvme", { form_factor: "M.2-2280", interface: "M.2 PCIe 4.0 x4" });
  const sata = p("ssd", { form_factor: '2.5"', interface: "SATA 6.0 Gb/s" });
  it("counts M.2 slots and SATA ports", () => {
    expect(found({ motherboard: board, storage: nvme }, [["storage", sata]])).toEqual([]);
    expect(found({ motherboard: board, storage: nvme }, [["storage", nvme]])).toEqual([
      "err:m2Slots",
    ]);
    expect(found({ motherboard: board, storage: sata }, [["storage", sata]])).toEqual([
      "err:sataPorts",
    ]);
  });
  it("flags SAS, U.2 and too few bays", () => {
    expect(found({ storage: p("disk", { interface: "SAS" }) })).toEqual(["warn:driveInterface"]);
    const disk = p("disk", { form_factor: '3.5"', interface: "SATA 6.0 Gb/s" });
    expect(
      found({ storage: disk, case: p("case", { drive_bays_35: 1 }) }, [["storage", disk]])
    ).toEqual(["warn:driveBays"]);
  });
});

describe("counts that used to go unchecked", () => {
  const ssd = p("ssd", { form_factor: '2.5"', interface: "SATA 6.0 Gb/s" });
  const disk = p("disk", { form_factor: '3.5"', interface: "SATA 6.0 Gb/s" });
  const nvme = p("nvme", { form_factor: "M.2-2280", interface: "M.2 PCIe 4.0 x4" });
  it("counts graphics cards against the x16 slots", () => {
    const card = p("card", { interface: "PCIe 5.0 x16 (uses x8)" });
    const motherboard = p("board", { pcie_x16_slots: 2 });
    expect(found({ motherboard, gpu: card }, [["gpu", card]])).toEqual([]);
    expect(
      found({ motherboard, gpu: card }, [
        ["gpu", card],
        ["gpu", card],
      ])
    ).toEqual(["warn:gpuSlots"]);
    expect(
      found({ motherboard, gpu: card }, [
        ["gpu", card],
        ["gpu", p("x1", { interface: "PCI-Ex1" })],
      ])
    ).toEqual([]);
  });
  it("counts SATA drives against the supply's SATA plugs", () => {
    const psu = p("psu", { sata_connectors: 2 });
    expect(
      found({ psu, storage: ssd }, [
        ["storage", ssd],
        ["storage", nvme],
      ])
    ).toEqual([]);
    expect(
      found({ psu, storage: ssd }, [
        ["storage", ssd],
        ["storage", disk],
      ])
    ).toEqual(["warn:psuSata"]);
  });
  it('lets a 2.5" drive use a free 3.5" bay, and no more', () => {
    const case_ = p("case", { drive_bays_25: 2, drive_bays_35: 1 });
    const two: Array<[string, Product]> = [
      ["storage", ssd],
      ["storage", ssd],
    ];
    expect(found({ case: case_, storage: ssd }, two)).toEqual([]);
    expect(found({ case: case_, storage: ssd }, [...two, ["storage", ssd]])).toEqual([
      "warn:driveBays25",
    ]);
    expect(found({ case: case_, storage: disk }, [...two, ["storage", ssd]])).toEqual([
      "warn:driveBays25",
    ]);
    expect(found({ case: p("case", { drive_bays_25: 1 }), storage: ssd }, two)).toEqual([]);
  });
  it("confirms the drives only when the board's counts are known", () => {
    const ok = (specs: ProductSpecs, ...drives: Product[]) =>
      canConfirmFit("m2Slots", { motherboard: p("board", specs) }, new Map([["storage", drives]]));
    expect(ok({ sata_ports: 4 }, nvme)).toBe(false);
    expect(ok({ m2_slots: ["2"] }, nvme)).toBe(true);
    expect(ok({ m2_slots: ["2"] }, nvme, ssd)).toBe(false);
    expect(ok({ sata_ports: 4 }, ssd)).toBe(true);
    expect(ok({ m2_slots: ["2"], sata_ports: 4 }, p("mystery"))).toBe(false);
  });
  it("counts the modules of a kit that only names them", () => {
    const kit = p("kit", { model: "Shadow III 2× 3200 CL16" });
    const plain = p("kit", { model: "Premier SO-DIMM" });
    expect([kit, plain, p("kit", { module_count: 4 })].map(memoryModules)).toEqual([2, null, 4]);
    expect(knownPartWattage("memory", kit)).toBe(10);
    const motherboard = p("board", { memory_slots: 2 });
    expect(found({ motherboard, memory: kit })).toEqual([]);
    expect(found({ motherboard, memory: kit }, [["memory", kit]])).toEqual(["err:memorySlots"]);
    expect(found({ motherboard, memory: plain }, [["memory", plain]])).toEqual([]);
    expect(
      found({ motherboard, memory: plain }, [
        ["memory", plain],
        ["memory", plain],
      ])
    ).toEqual(["err:memorySlots"]);
  });
});

describe("power supply", () => {
  const card = (plug: string, tdp: number, chipset = "Radeon RX 9070 XT") =>
    p("card", { external_power: [plug], tdp_w: tdp, chipset });
  const psu = (specs: ProductSpecs) => p("psu", { wattage_w: 1000, type: "ATX", ...specs });
  it("counts the card's plugs", () => {
    expect(
      found({ gpu: card("3x8-pin", 304), psu: psu({ pcie8_connectors: 2, pcie16_connectors: 1 }) })
    ).toEqual(["warn:gpuPlugs"]);
    expect(found({ gpu: card("3x8-pin", 304), psu: psu({ pcie62_connectors: 4 }) })).toEqual([]);
    // One 8-pin and the slot carry 225 W, so the sheet is wrong.
    expect(found({ gpu: card("1x8-pin", 304), psu: psu({ pcie8_connectors: 1 }) })).toEqual([
      "warn:gpuPlugs",
    ]);
    expect(
      found({
        gpu: card("1x16-pin", 360, "GeForce RTX 5080"),
        psu: psu({ pcie16_connectors: 0, pcie8_connectors: 4 }),
      })
    ).toEqual(["note:gpuAdapter"]);
    expect(
      found({
        gpu: card("3x8-pin", 300, "GeForce RTX 5070 Ti"),
        psu: psu({ pcie16_connectors: 1, pcie8_connectors: 2 }),
      })
    ).toEqual([]);
  });
  it("lets one 16-pin cable stand in for one adapter, and never for an older card's sockets", () => {
    const supply = psu({ pcie16_connectors: 1, pcie8_connectors: 2 });
    const old = card("2x8-pin", 220, "GeForce RTX 3070");
    expect(found({ gpu: old, psu: supply })).toEqual([]);
    expect(found({ gpu: old, psu: supply }, [["gpu", old]])).toEqual(["warn:gpuPlugs"]);
    const adapted = card("3x8-pin", 300, "GeForce RTX 5070 Ti");
    expect(found({ gpu: adapted, psu: supply }, [["gpu", adapted]])).toEqual(["warn:gpuPlugs"]);
  });
  it("says when a part's draw is unknown and refuses to confirm the supply", () => {
    const gpu = p("Quadro", { chipset: "Quadro NVS" });
    const cpu = p("AMD Ryzen 7 7700", { tdp_w: 65 });
    expect(found({ cpu, gpu, psu: psu({}) })).toEqual(["warn:powerUnknown"]);
    expect(canConfirmFit("psuLow", { cpu, psu: psu({}) }, new Map([["gpu", [gpu]]]))).toBe(false);
  });
  it("questions an ATX supply in a tiny case and a server supply in a tower", () => {
    const tiny = p("case", { mb_form_factors: ["Mini-DTX", "Mini ITX"], volume_l: 18 });
    const tower = p("case", { mb_form_factors: ["ATX"], volume_l: 45, type: "Mid Tower" });
    expect(found({ psu: psu({}), case: tiny })).toEqual(["warn:psuSize"]);
    expect(found({ psu: psu({ type: "SFX" }), case: tiny })).toEqual([]);
    expect(found({ psu: psu({}), case: tower })).toEqual([]);
    expect(found({ psu: psu({ type: "2U" }), case: tower })).toEqual(["warn:psuSize"]);
  });
  it("goes by the sizes the case lists when it lists them", () => {
    const small = (psu_support: string[]) =>
      p("case", { mb_form_factors: ["Mini ITX"], volume_l: 12, psu_support });
    expect(found({ psu: psu({}), case: small(["SFX", "SFX-L"]) })).toEqual(["err:psuFit"]);
    expect(found({ psu: psu({}), case: small(["ATX"]) })).toEqual([]);
    expect(found({ psu: psu({ type: "SFX" }), case: small(["SFX", "SFX-L"]) })).toEqual([]);
    expect(found({ psu: psu({ type: "SFX" }), case: small(["ATX"]) })).toEqual(["note:psuFit"]);
    expect(found({ psu: psu({ type: "SFX" }), case: small(["External"]) })).toEqual(["err:psuFit"]);
    expect(found({ psu: psu({ type: "Flex ATX" }), case: small(["ATX"]) })).toEqual(["err:psuFit"]);
  });
  it("hides a supply that cannot fit, and keeps one that needs a bracket", () => {
    const shown = (type: string, sizes: string[]) =>
      isProductCompatibleWithBuild(psu({ type }), "psu", {
        case: p("case", { psu_support: sizes }),
      });
    expect(shown("ATX", ["SFX", "SFX-L"])).toBe(false);
    expect(shown("SFX", ["SFX", "SFX-L"])).toBe(true);
    expect(shown("SFX", ["ATX"])).toBe(true);
  });
});

describe("a finished build", () => {
  const base = {
    motherboard: p("MSI B850", { socket: "AM5", memory_type: "DDR5" }),
    memory: p("kit", { memory_type: "DDR5" }),
    psu: p("psu", { wattage_w: 850 }),
  };
  const cpu = (graphics: string, cooler: boolean) =>
    p("AMD Ryzen 5 7500F", {
      socket: "AM5",
      tdp_w: 65,
      integrated_graphics: graphics,
      includes_cooler: cooler,
    });
  it("needs a display output and a cooler", () => {
    expect(found({ ...base, cpu: cpu("No", false) })).toEqual(["warn:noDisplay", "warn:noCooler"]);
    expect(found({ ...base, cpu: cpu("Radeon", true) })).toEqual([]);
  });
  it("does not nag while parts are still missing", () => {
    expect(found({ cpu: cpu("No", false), motherboard: base.motherboard })).toEqual([]);
  });
});

it("warns that rear-connector boards need a case made for them", () => {
  const board = p("ASUS TUF Gaming B850-BTF W WIFI7");
  expect(found({ motherboard: board, case: p("Plain case") })).toEqual(["warn:rearConnectors"]);
  expect(found({ motherboard: board, case: p("MSI MAG Pano 110R PZ White") })).toEqual([]);
});
