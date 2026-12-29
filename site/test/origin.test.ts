import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { DEFAULT_ORIGIN } from "../ops-worker";

const read = (file: string) => readFileSync(path.resolve(import.meta.dirname, "..", file), "utf8");

describe("public origin", () => {
  it("is the same in page metadata, robots, sitemap default and the Worker", () => {
    const html = read("index.html");
    const urls = [
      html.match(/rel="canonical" href="([^"]+)"/)?.[1],
      html.match(/property="og:url" content="([^"]+)"/)?.[1],
      html.match(/property="og:image" content="([^"]+)"/)?.[1],
      html.match(/name="twitter:image" content="([^"]+)"/)?.[1],
      read("public/robots.txt").match(/^Sitemap: (\S+)/m)?.[1],
      read("scripts/copy-data.mjs").match(/SITE_ORIGIN \?\? "([^"]+)"/)?.[1],
    ];
    for (const url of urls) expect(new URL(url ?? "").origin).toBe(DEFAULT_ORIGIN);
  });
});
