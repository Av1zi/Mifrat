// Writes one HTML file per public page into dist/, plus the sitemap, after the
// Vite build: what each file holds is decided in src/staticPages.ts. Static
// files are free and unlimited on Cloudflare, so a crawler reading all of them
// costs no Worker requests. The limit is 20,000 files per deploy, images included.
import { mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";
import { writeTable } from "./preview-layout.mjs";

const site = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const dist = path.join(site, "dist");
const readJson = (file) => JSON.parse(readFileSync(path.join(dist, "data", "site", file), "utf8"));

const load = async (file) => (await runnerImport(path.join(site, "src", file), { root: site, configFile: false, logLevel: "error" })).module;
const { appShell, movedPages, pageFile, SITE_ORIGIN, sitemap, staticPages } = await load("staticPages.ts");

const origin = (process.env.SITE_ORIGIN ?? SITE_ORIGIN).replace(/\/+$/, "");
const meta = readJson("meta.json");
const products = new Map(meta.categories.map((c) => [c.id, readJson(`${c.id}.json`)]));
const stores = new Set([...products.values()].flat().flatMap((p) => p.offers.map((o) => o.vendor))).size;
const pages = staticPages(meta, products, stores, origin);

const shell = readFileSync(path.join(dist, "index.html"), "utf8");
const write = (name, text) => {
  const file = path.join(dist, name);
  mkdirSync(path.dirname(file), { recursive: true });
  writeFileSync(file, text);
};
write("app.html", appShell(shell));
for (const page of pages) {
  write(page.path === "/" ? "index.html" : `${decodeURIComponent(page.path)}.html`, pageFile(shell, page, origin));
}
write("sitemap.xml", sitemap(pages, origin));
write("data/moved.txt", writeTable(movedPages(readJson("aliases.json"), products)));

const files = readdirSync(dist, { recursive: true, withFileTypes: true }).filter((f) => f.isFile()).length;
console.log(`[build-pages] wrote ${pages.length} pages; dist has ${files} files (Cloudflare takes 20,000)`);
if (files > 18_000) console.warn("[build-pages] WARNING: close to Cloudflare's limit of 20,000 files per deploy");
