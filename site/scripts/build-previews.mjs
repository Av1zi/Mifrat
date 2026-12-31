// Draws the pieces of the preview picture a chat app shows for a build link
// (/list/<id>), into public/previews/. preview-worker.ts puts them together.
//
//   products.txt    id -> [name, price, Eilat price, file]
//   retired.txt     old id -> the id that holds its listings now
//   ui.bin          background, digits, labels and count badges
//   <hash>.bin      one part: its big card and its small photo
//
// Runs before `npm run build`, after copy-data.mjs. See "Link previews" in README.md.
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { isMainThread, parentPort, Worker, workerData } from "node:worker_threads";
import { availableParallelism } from "node:os";
import sharp from "sharp";
import { loadFont } from "./preview-font.mjs";
import { encodePiece, packPieces } from "./preview-jpeg.mjs";
import * as L from "./preview-layout.mjs";

const site = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const dataDir = path.join(site, "public", "data", "site");
const outDir = path.join(site, "public", L.PREVIEW_DIR);

// The light theme's colours (src/styles/tokens.css).
const C = { bg: "#f1f3f6", surface: "#ffffff", line: "#dce1e8", text: "#0e1626", muted: "#5a6780", brand: "#2457d6", brandSoft: "#e8eefc", eilat: "#1b44aa", price: "#0a6b41", ink: "#0f1a2e", inkText: "#a3b1c6", white: "#ffffff" };

const TAGS = { cpu: "CPU", gpu: "GPU", memory: "RAM", motherboard: "Motherboard", storage: "Storage", psu: "Power supply", case: "Case", cpu_cooler: "Cooler", case_fan: "Fan", accessories: "Accessory" };

const font = (weight) =>
  loadFont(
    ["latin", "latin-ext", "hebrew"].map((part) =>
      path.join(site, "node_modules/@fontsource/ibm-plex-sans-hebrew/files", `ibm-plex-sans-hebrew-${part}-${weight}-normal.woff`)
    )
  );
const bold = font(700);
const semibold = font(600);
const regular = font(500);

const rect = (x, y, width, height, fill, extra = "") => `<rect x="${x}" y="${y}" width="${width}" height="${height}" fill="${fill}" ${extra}/>`;
const centred = (face, text, middle, baseline, size, fill) => face.path(text, middle - face.width(text, size) / 2, baseline, size, fill);

async function draw(width, height, svg, photos = []) {
  const { data } = await sharp(Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">${svg}</svg>`))
    .composite(photos)
    .flatten({ background: C.surface })
    .removeAlpha()
    .toColourspace("srgb")
    .raw()
    .toBuffer({ resolveWithObject: true });
  return encodePiece(data, width, height);
}

// ---- one part -------------------------------------------------------------------

/** The rectangle inside the white margins. sharp's own trim() takes four times as long. */
function insideMargins(data, { width, height, channels }) {
  let [left, top, right, bottom] = [width, height, -1, -1];
  for (let y = 0, at = 0; y < height; y++) {
    for (let x = 0; x < width; x++, at += channels) {
      if (data[at] > 243 && data[at + 1] > 243 && data[at + 2] > 243) continue;
      if (x < left) left = x;
      if (x > right) right = x;
      if (y < top) top = y;
      bottom = y;
    }
  }
  return right < 0 ? { left: 0, top: 0, width, height } : { left, top, width: right - left + 1, height: bottom - top + 1 };
}

/** The photo without its empty margins, small enough for a card; null when there is none. */
async function readPhoto(file) {
  if (!file) return null;
  const full = await sharp(file).flatten({ background: C.surface }).removeAlpha().toColourspace("srgb").raw().toBuffer({ resolveWithObject: true });
  return sharp(full.data, asRaw(full))
    .extract(insideMargins(full.data, full.info))
    .resize(L.CARD.width - 40, 184, { fit: "inside" })
    .raw()
    .toBuffer({ resolveWithObject: true });
}

const asRaw = ({ info }) => ({ raw: { width: info.width, height: info.height, channels: info.channels } });

/** The photo in the middle of a box, as sharp's composite() wants it. */
function inBox(photo, left, top, width, height) {
  const { info } = photo;
  return { input: photo.data, ...asRaw(photo), left: left + ((width - info.width) >> 1), top: top + ((height - info.height) >> 1) };
}

/** Drops the part number some names end with: "... 16GB (N506TWF2OC-8GD)". "(2x16GB)" stays. */
const shortName = (name) => name.replace(/\s*\((?!\d+\s*x)[A-Z0-9][A-Z0-9._/-]{4,}\)\s*$/i, "");

async function partPieces({ name, category, image }) {
  const { width, height } = L.CARD;
  const { size } = L.MINI;
  const photo = await readPhoto(image);
  const small = photo && (await sharp(photo.data, asRaw(photo)).resize(size - 18, size - 18, { fit: "inside" }).raw().toBuffer({ resolveWithObject: true }));
  const tag = TAGS[category] ?? "Part";
  const tagWidth = semibold.width(tag, 22) + 24;
  const lines = semibold.wrap(name, 28, width - 40, 3);
  const initials = (middle, baseline, size) => (photo ? "" : centred(bold, name.slice(0, 2).toUpperCase(), middle, baseline, size, C.muted));
  const card = await draw(
    width,
    height,
    rect(0, 0, width, height, C.bg) +
      rect(1, 1, width - 2, height - 2, C.surface, `rx="14" stroke="${C.line}" stroke-width="2"`) +
      initials(width / 2, 130, 72) +
      rect(20, 208, tagWidth, 32, C.brandSoft, 'rx="6"') +
      semibold.path(tag, 32, 232, 22, C.eilat) +
      lines.map((line, i) => semibold.path(line, 20, 271 + i * 32, 28, C.text)).join(""),
    photo ? [inBox(photo, 20, 14, width - 40, 184)] : []
  );
  const mini = await draw(
    size,
    size,
    rect(0, 0, size, size, C.surface) + rect(1, 1, size - 2, size - 2, C.surface, `rx="10" stroke="${C.line}" stroke-width="2"`) + initials(size / 2, 54, 30),
    small ? [inBox(small, 9, 9, size - 18, size - 18)] : []
  );
  return packPieces({ card, mini });
}

// ---- shared pieces ----------------------------------------------------------------

async function uiPieces(updated) {
  const pieces = {};
  // Chat apps keep a picture for days, so it says how old its prices are.
  const day = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Jerusalem", dateStyle: "short" }).format(new Date(updated)).replaceAll("/", ".");
  const asOf = `Prices as of ${day}`;
  const chip =
    '<rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/>' +
    '<path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/>';
  pieces.base = await draw(
    L.WIDTH,
    Math.ceil(L.HEIGHT / 8) * 8,
    rect(0, 0, L.WIDTH, 96, C.ink) +
      rect(0, 96, L.WIDTH, L.ROW_TOP - 96, C.bg) +
      rect(0, L.ROW_TOP, L.WIDTH, 160, C.surface) +
      rect(0, L.ROW_TOP, L.WIDTH, 2, C.line) +
      rect(32, 20, 56, 56, C.brand, 'rx="12"') +
      `<g transform="translate(42 30) scale(1.5)" fill="none" stroke="${C.white}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${chip}</g>` +
      bold.path("mifrat.me", 106, 62, 42, C.white) +
      regular.path(asOf, L.WIDTH - 32 - regular.width(asOf, 24), 57, 24, C.inkText)
  );

  const amounts = async (prefix, box, size, baseline, color) => {
    for (const [name, char, width] of [...[..."0123456789"].map((d) => [d, d, box.digit]), [",", ",", box.comma], ["sign", "₪", box.sign]]) {
      pieces[`${prefix}${name}`] = await draw(width, box.height, rect(0, 0, width, box.height, C.surface) + centred(bold, char, width / 2, baseline, size, color));
    }
  };
  await amounts("price-", L.PRICE, 66, 60, C.price);
  await amounts("eilat-", L.EILAT, 40, 38, C.eilat);

  // Hebrew and English side by side, each drawn on its own so neither is reordered.
  const label = (hebrew, english, color) => {
    const at = 2 + semibold.width(hebrew, 22) + 9;
    const width = Math.ceil((at + regular.width(english, 22)) / 8) * 8;
    return draw(width, L.LABEL_HEIGHT, rect(0, 0, width, L.LABEL_HEIGHT, C.surface) + semibold.path(hebrew, 2, 18, 22, color) + regular.path(english, at, 18, 22, C.muted));
  };
  pieces["label-price"] = await label("מחיר", "Price", C.text);
  pieces["label-eilat"] = await label("מחיר באילת", "Eilat", C.eilat);

  for (const [name, char, width] of [...[..."0123456789"].map((d) => [d, d, L.NOTE.digit]), ["/", "/", L.NOTE.slash]]) {
    pieces[`note-${name}`] = await draw(width, L.NOTE.height, rect(0, 0, width, L.NOTE.height, C.surface) + centred(semibold, char, width / 2, 18, 20, C.muted));
  }
  pieces["note-parts"] = await draw(L.NOTE.textWidth, L.NOTE.height, rect(0, 0, L.NOTE.textWidth, L.NOTE.height, C.surface) + regular.path("parts", 6, 18, 20, C.muted));

  for (let n = 2; n <= L.MAX_COUNT; n++) {
    const { width, height } = L.BADGE;
    pieces[`x${n}`] = await draw(width, height, rect(0, 0, width, height, C.surface) + rect(1, 1, width - 2, height - 2, C.brand, 'rx="8"') + centred(bold, `×${n}`, width / 2, 23, 21, C.white));
  }
  const { size } = L.MINI;
  for (let n = 1; n <= L.MAX_COUNT; n++) {
    const text = n === L.MAX_COUNT ? `${n}+` : `+${n}`;
    pieces[`more${n}`] = await draw(size, size, rect(0, 0, size, size, C.surface) + rect(1, 1, size - 2, size - 2, C.bg, 'rx="10"') + centred(bold, text, size / 2, 54, 30, C.muted));
  }
  return packPieces(pieces);
}

// ---- the run ------------------------------------------------------------------------

function readParts(categories) {
  const parts = [];
  for (const { id: category } of categories) {
    const file = path.join(dataDir, `${category}.json`);
    if (!existsSync(file)) continue;
    for (const p of JSON.parse(readFileSync(file, "utf8"))) {
      const image = typeof p.image === "string" && /^\/images\/[^/]+\/[^/]+$/.test(p.image) ? path.join(site, "public", p.image) : null;
      const name = shortName(p.name?.trim() || p.brand || p.id);
      parts.push({ id: p.id, name, category, price: p.min_price ?? null, eilat: p.eilat_min_price ?? null, image: image && existsSync(image) ? image : null });
    }
  }
  return parts;
}

function writeTables(products, aliases) {
  const retired = {};
  for (const old of Object.keys(aliases)) {
    let id = old;
    for (let hop = 0; hop < 8 && !Object.hasOwn(products, id) && Object.hasOwn(aliases, id); hop++) id = aliases[id];
    if (id !== old && Object.hasOwn(products, id)) retired[old] = id;
  }
  writeFileSync(path.join(outDir, "products.txt"), L.writeTable(products));
  writeFileSync(path.join(outDir, "retired.txt"), L.writeTable(retired));
}

async function drawParts(parts) {
  const rows = [];
  const queue = [...parts];
  const run = async () => {
    for (let part = queue.pop(); part; part = queue.pop()) {
      const pack = await partPieces(part);
      const file = createHash("sha256").update(pack).digest("hex").slice(0, 16);
      writeFileSync(path.join(outDir, `${file}.bin`), pack);
      rows.push([part.id, [part.name, part.price, part.eilat, file]]);
    }
  };
  await Promise.all([run(), run()]);
  return rows;
}

if (isMainThread) {
  const started = Date.now();
  rmSync(outDir, { recursive: true, force: true });
  mkdirSync(outDir, { recursive: true });
  const { categories, generated_at } = JSON.parse(readFileSync(path.join(dataDir, "meta.json"), "utf8"));
  const parts = readParts(categories);
  const threads = Math.max(1, availableParallelism());
  const jobs = Array.from({ length: threads }, (_, i) => parts.filter((_, n) => n % threads === i));
  const drawn = Promise.all(
    jobs.map(
      (job) =>
        new Promise((resolve, reject) => {
          const worker = new Worker(fileURLToPath(import.meta.url), { workerData: job });
          worker.once("message", resolve);
          worker.once("error", reject);
        })
    )
  );
  const ui = await uiPieces(generated_at);
  writeFileSync(path.join(outDir, "ui.bin"), ui);
  const rows = (await drawn).flat();
  writeTables(Object.fromEntries(rows), JSON.parse(readFileSync(path.join(dataDir, "aliases.json"), "utf8")));
  console.log(`[build-previews] ${rows.length} parts in ${((Date.now() - started) / 1000).toFixed(1)}s -> ${outDir}`);
} else {
  sharp.concurrency(1);
  parentPort.postMessage(await drawParts(workerData));
}
