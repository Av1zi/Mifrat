import { describe, expect, it } from "vitest";
import { vendorLogo } from "../src/ui/vendor";

describe("store logos", () => {
  it("has a logo for every store the site can list", () => {
    for (const id of ["tms", "onepc", "1pc", "ivory", "yahav", "ksp"])
      expect(vendorLogo(id).value).toContain("<img");
  });
  it("falls back to initials for a store without one", () => {
    expect(vendorLogo("plonter").value).toContain("PLO");
  });
});
