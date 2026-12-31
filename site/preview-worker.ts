/**
 * Link previews: what Discord, WhatsApp, Telegram and other apps show under a
 * /list/<id> link. listPage() writes the text into the page's Open Graph tags
 * and previewImage() makes the picture: the three main parts, small photos of
 * the rest, and the regular and Eilat totals.
 *
 * The picture is assembled from pieces that scripts/build-previews.mjs made at
 * build time (public/previews/), because drawing one here would take far more
 * than the free plan's 10 ms of CPU. See scripts/preview-jpeg.mjs.
 */
import { composeJpeg, openPack, type Piece, type Placed } from "./scripts/preview-jpeg.mjs";
import * as L from "./scripts/preview-layout.mjs";
import { BUILD_SLOTS } from "./src/build";
import { PAGE_BUILD_ID } from "./src/lists";
import type { BuildMap } from "./src/state";
import { esc } from "./src/utils";

interface Assets {
  fetch(request: Request): Promise<Response>;
}

type ProductRow = [name: string, price: number | null, eilat: number | null, file: string];

export interface PreviewPart {
  slot: string;
  count: number;
  /** null: no longer in the catalog. */
  product: ProductRow | null;
}

/** The parts people ask about first, then what stands in for one that is missing. */
const SLOT_ORDER = ["cpu", "gpu", "memory", "motherboard", "storage", "cooler", "psu", "case", "extras"];
const MAIN_SLOTS = 3;
const SHORT_LABELS: Record<string, string> = { gpu: "GPU", memory: "RAM", psu: "PSU" };

async function asset(assets: Assets, origin: string, path: string): Promise<Response> {
  const res = await assets.fetch(new Request(origin + path));
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res;
}

// The files belong to this deploy and a new deploy starts new Workers, so what
// one request has read stays right for the next.
const tables = new Map<string, Promise<string>>();
let ui: Promise<(name: string) => Piece> | null = null;

function loadTable(assets: Assets, origin: string, name: "products" | "retired"): Promise<string> {
  let table = tables.get(name);
  if (!table) {
    table = asset(assets, origin, `${L.PREVIEW_DIR}/${name}.txt`).then((res) => res.text());
    tables.set(name, table);
    table.catch(() => tables.delete(name));
  }
  return table;
}

async function loadPack(assets: Assets, origin: string, file: string): Promise<(name: string) => Piece> {
  const res = await asset(assets, origin, `${L.PREVIEW_DIR}/${file}.bin`);
  return openPack(new Uint8Array(await res.arrayBuffer()));
}

function loadUi(assets: Assets, origin: string): Promise<(name: string) => Piece> {
  ui ??= loadPack(assets, origin, "ui").catch((err) => {
    ui = null;
    throw err;
  });
  return ui;
}

/** The build's parts in display order, equal ones counted together. */
export async function findParts(build: BuildMap, assets: Assets, origin: string): Promise<PreviewPart[]> {
  const catalog = await loadTable(assets, origin, "products");
  const products = new Map<string, ProductRow | null>();
  const productOf = (id: string): ProductRow | null => {
    if (!products.has(id)) products.set(id, L.findRow<ProductRow>(catalog, id));
    return products.get(id) ?? null;
  };
  let retired = "";
  if (Object.values(build).flat().some((id) => !productOf(id))) {
    retired = await loadTable(assets, origin, "retired").catch(() => "");
  }
  const current = (id: string): string => (productOf(id) ? id : L.findRow<string>(retired, id) ?? id);
  const parts: PreviewPart[] = [];
  for (const slot of SLOT_ORDER) {
    const counts = new Map<string, number>();
    for (const id of (build[slot] ?? []).map(current)) counts.set(id, (counts.get(id) ?? 0) + 1);
    for (const [id, count] of counts) parts.push({ slot, count, product: productOf(id) });
  }
  return parts;
}

interface Total {
  amount: number;
  /** Parts that have this price, out of `BuildFacts.count`. */
  priced: number;
}

export interface BuildFacts {
  count: number;
  price: Total;
  eilat: Total;
  lines: string[];
}

function sum(parts: PreviewPart[], column: 1 | 2): Total {
  const total: Total = { amount: 0, priced: 0 };
  for (const { product, count } of parts) {
    const price = product?.[column];
    if (!price || price <= 0) continue;
    total.amount += price * count;
    total.priced += count;
  }
  total.amount = Math.round(total.amount);
  return total;
}

function labelOf(slot: string): string {
  return SHORT_LABELS[slot] ?? BUILD_SLOTS.find((s) => s.id === slot)?.label.en ?? slot;
}

export function buildFacts(parts: PreviewPart[]): BuildFacts {
  return {
    count: parts.reduce((n, part) => n + part.count, 0),
    price: sum(parts, 1),
    eilat: sum(parts, 2),
    lines: mainFirst(parts)
      .flat()
      .map(({ slot, count, product }) => `${labelOf(slot)}: ${count > 1 ? `${count}× ` : ""}${product[0]}`),
  };
}

type KnownPart = PreviewPart & { product: ProductRow };

/** [the parts with a big card, the rest]: one per slot first, so two SSDs never push out the RAM. */
function mainFirst(parts: PreviewPart[]): [KnownPart[], KnownPart[]] {
  const known = parts.filter((part): part is KnownPart => part.product !== null);
  const firsts = known.filter((part, i) => known.findIndex((p) => p.slot === part.slot) === i);
  const main = [...firsts, ...known.filter((part) => !firsts.includes(part))].slice(0, MAIN_SLOTS);
  return [main, known.filter((part) => !main.includes(part))];
}

// ---- the picture ---------------------------------------------------------------

/** 14517 -> "14,517". toLocaleString() starts Intl, which alone can take over 10 ms of CPU. */
const digits = (amount: number): string => String(amount).replace(/\B(?=(\d{3})+$)/g, ",");

/** null when no part of the build is in the catalog any more. */
export async function previewImage(parts: PreviewPart[], assets: Assets, origin: string): Promise<Uint8Array | null> {
  const [main, rest] = mainFirst(parts);
  if (main.length === 0) return null;
  const { count, price, eilat } = buildFacts(parts);
  const piece = await loadUi(assets, origin);

  const placed: Placed[] = [{ piece: piece("base"), x: 0, y: 0 }];
  /** Places one piece and returns where the next one starts. */
  const put = (name: string, x: number, y: number): number => {
    const p = piece(name);
    placed.push({ piece: p, x, y });
    return x + p.cols * 8;
  };
  const badge = (n: number, right: number, bottom: number): void => {
    if (n > 1) put(`x${Math.min(n, L.MAX_COUNT)}`, right - L.BADGE.width, bottom - L.BADGE.height);
  };
  const putAmount = (kind: "price" | "eilat", total: Total, x: number, box: L.Amount): number => {
    if (total.priced === 0) return x;
    let right = put(`label-${kind}`, x, box.labelY);
    if (total.priced < count) {
      // A sum of some of the parts must not pass for the price of the build.
      const below = kind === "eilat";
      let at = below ? x : right + 8;
      const y = below ? L.EILAT.noteY : box.labelY;
      for (const char of `${total.priced}/${count}`) at = put(`note-${char}`, at, y);
      right = Math.max(right, put("note-parts", at, y));
    }
    let at = put(`${kind}-sign`, x, box.amountY);
    for (const char of digits(total.amount)) at = put(`${kind}-${char}`, at, box.amountY);
    return Math.max(right, at);
  };

  let used = putAmount("price", price, L.PRICE.x, L.PRICE);
  used = putAmount("eilat", eilat, Math.max(L.EILAT.x, used + 24), L.EILAT);

  const step = L.MINI.size + L.MINI.gap;
  const edge = L.WIDTH - L.PRICE.x;
  const room = Math.min(L.MINI.max, Math.floor((edge + L.MINI.gap - used - 24) / step));
  const shown = rest.length > room ? rest.slice(0, Math.max(0, room - 1)) : rest;
  const hidden = rest.length - shown.length;

  const packs = await Promise.all([...main, ...shown].map(({ product }) => loadPack(assets, origin, product[3])));
  L.cardXs(main.length).forEach((x, i) => {
    placed.push({ piece: packs[i]("card"), x, y: L.CARD.y });
    badge(main[i].count, x + L.CARD.width - 16, L.CARD.y + 16 + L.BADGE.height);
  });
  let x = edge + L.MINI.gap - step * (shown.length + (hidden > 0 && room > 0 ? 1 : 0));
  shown.forEach((part, i) => {
    placed.push({ piece: packs[main.length + i]("mini"), x, y: L.MINI.y });
    badge(part.count, x + L.MINI.size, L.MINI.y + L.MINI.size);
    x += step;
  });
  if (hidden > 0 && room > 0) put(`more${Math.min(hidden, L.MAX_COUNT)}`, x, L.MINI.y);
  return composeJpeg(L.WIDTH, L.HEIGHT, placed);
}

// ---- the text ------------------------------------------------------------------

function setMeta(html: string, name: string, value: string): string {
  const tag = new RegExp(`(<meta\\s+(?:name|property)="${name}"\\s+content=")[^"]*"`);
  return html.replace(tag, (_all, start: string) => `${start}${esc(value)}"`);
}

/** Changes with the price, so apps that keep pictures fetch the new one. */
export function pictureVersion({ price, eilat }: BuildFacts): string {
  return `${price.amount}-${eilat.amount}`;
}

/** The app's HTML with this build's preview tags, and the build for the app to open. */
export function listPage(html: string, origin: string, id: string, build: BuildMap, facts: BuildFacts): string {
  const { count, price, eilat, lines } = facts;
  const title =
    price.priced === count
      ? `מפרט מחשב: ₪${digits(price.amount)}${eilat.priced === count ? ` · באילת: ₪${digits(eilat.amount)}` : ""}`
      : "מפרט מחשב";
  const path = encodeURIComponent(id);
  const tags: Record<string, string> = {
    "og:url": `${origin}/list/${path}`,
    "og:title": title,
    "og:description": lines.join("\n") || "קישור למפרט מחשב",
    "og:image": `${origin}/api/preview/${path}.jpg?v=${pictureVersion(facts)}`,
  };
  tags["twitter:title"] = tags["og:title"];
  tags["twitter:description"] = tags["og:description"];
  tags["twitter:image"] = tags["og:image"];
  for (const [name, value] of Object.entries(tags)) html = setMeta(html, name, value);
  const data = JSON.stringify({ id, build }).replace(/</g, "\\u003c");
  return html.replace("</head>", () => `<script type="application/json" id="${PAGE_BUILD_ID}">${data}</script></head>`);
}
