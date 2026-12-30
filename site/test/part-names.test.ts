import { describe, expect, it } from "vitest";
import { partNumberOf, rememberedPartName, rememberPartNames } from "../src/partNames";

describe("names of parts that left the catalog", () => {
  it("remembers the names of parts seen in a build", () => {
    rememberPartNames([["mpn:psu:a", "Corsair RM750e"]]);
    rememberPartNames([["mpn:psu:b", "Antec 850W"]]);
    expect(rememberedPartName("mpn:psu:a")).toBe("Corsair RM750e");
    expect(rememberedPartName("mpn:psu:b")).toBe("Antec 850W");
    expect(rememberedPartName("mpn:psu:c")).toBeNull();
  });

  it("reads a part number only out of ids that hold one", () => {
    expect(partNumberOf("mpn:memory:ct16g4dfra32a")).toBe("CT16G4DFRA32A");
    expect(partNumberOf("model:cpu:ryzen79800x3d-tray")).toBeNull();
  });
});
