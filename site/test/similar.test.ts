import { describe, expect, it } from "vitest";
import { similarProducts } from "../src/views/product/similarRank";
import { product } from "./fixtures";

const gpu = (id: string, chipset: string, memory_gb: number, min_price: number, extra = {}) =>
  product(id, id, { chipset, memory_gb }, { category: "gpu", min_price, ...extra });
const ids = (list: Array<{ id: string }>): string[] => list.map((p) => p.id);

describe("similar products", () => {
  const base = gpu("base", "GeForce RTX 5060", 8, 1500);

  it("puts the same graphics chip first, nearest price first, then one alternative", () => {
    const all = [
      base,
      gpu("5070", "GeForce RTX 5070", 12, 2900),
      gpu("9060xt", "Radeon RX 9060 XT", 8, 1520),
      gpu("same-dearer", "GeForce RTX 5060", 8, 1900),
      gpu("same-close", "GeForce RTX 5060", 8, 1480),
      gpu("same-cheaper", "GeForce RTX 5060", 8, 1300),
    ];
    expect(ids(similarProducts(base, all, "main"))).toEqual([
      "same-close",
      "same-cheaper",
      "same-dearer",
      "9060xt",
    ]);
  });

  it("keeps a place for another chip at that price when the same chip could fill the list", () => {
    const same = Array.from({ length: 12 }, (_, i) =>
      gpu(`s${i}`, "GeForce RTX 5060", 8, 1500 + i)
    );
    const list = ids(
      similarProducts(base, [base, ...same, gpu("alt", "Radeon RX 9060 XT", 8, 1500)], "main")
    );
    expect(list).toHaveLength(8);
    expect(list[7]).toBe("alt");
  });

  it("leaves out sold-out parts and parts far above the price", () => {
    const all = [
      base,
      gpu("gone", "GeForce RTX 5060", 8, 1500, { in_stock: false }),
      gpu("double", "GeForce RTX 5060", 8, 3000),
    ];
    expect(similarProducts(base, all, "main")).toEqual([]);
  });

  it("never offers memory of another type", () => {
    const kit = (id: string, memory_type: string) =>
      product(id, id, { memory_type, form_factor: "DIMM", total_gb: 16 }, { category: "memory" });
    const mine = kit("mine", "DDR5");
    expect(
      ids(similarProducts(mine, [mine, kit("ddr4", "DDR4"), kit("ddr5", "DDR5")], "main"))
    ).toEqual(["ddr5"]);
  });
});
