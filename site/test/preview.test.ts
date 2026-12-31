import sharp from "sharp";
import { afterEach, describe, expect, it, vi } from "vitest";
import indexHtml from "../index.html?raw";
import {
  composeJpeg,
  encodePiece,
  openPack,
  openPiece,
  packPieces,
} from "../scripts/preview-jpeg.mjs";
import * as L from "../scripts/preview-layout.mjs";
import { fetchListBuild, PAGE_BUILD_ID } from "../src/lists";

const ORIGIN = "https://mifrat.example";
type Rgb = [number, number, number];

function flat(width: number, height: number, color: Rgb): Uint8Array {
  const rgb = new Uint8Array(width * height * 3);
  for (let i = 0; i < rgb.length; i++) rgb[i] = color[i % 3];
  return encodePiece(rgb, width, height);
}

async function decode(jpeg: Uint8Array) {
  const { data, info } = await sharp(jpeg, { failOn: "warning" })
    .raw()
    .toBuffer({ resolveWithObject: true });
  const at = (x: number, y: number): Rgb => {
    const i = (y * info.width + x) * info.channels;
    return [data[i], data[i + 1], data[i + 2]];
  };
  return { info, at };
}

const near = (a: Rgb, b: Rgb): boolean => a.every((v, i) => Math.abs(v - b[i]) <= 6);

const RED: Rgb = [200, 30, 40];
const BLUE: Rgb = [20, 60, 210];
const WHITE: Rgb = [255, 255, 255];

describe("JPEG pieces", () => {
  it("keeps the pixels of a photo-like piece", async () => {
    const rgb = new Uint8Array(64 * 48 * 3);
    for (let i = 0; i < 64 * 48; i++) {
      rgb[i * 3] = (i % 64) * 4;
      rgb[i * 3 + 1] = Math.floor(i / 64) * 5;
      rgb[i * 3 + 2] = 128 + 100 * Math.sin(i / 9);
    }
    const { at } = await decode(
      composeJpeg(64, 48, [{ piece: openPiece(encodePiece(rgb, 64, 48)), x: 0, y: 0 }])
    );
    let off = 0;
    for (let y = 0; y < 48; y++)
      for (let x = 0; x < 64; x++) off += Math.abs(at(x, y)[0] - rgb[(y * 64 + x) * 3]);
    expect(off / (64 * 48)).toBeLessThan(6);
  });

  it("places pieces over each other, in place, and cuts them at the edge", async () => {
    const jpeg = composeJpeg(100, 60, [
      { piece: openPiece(flat(104, 64, WHITE)), x: 0, y: 0 },
      { piece: openPiece(flat(32, 16, RED)), x: 16, y: 8 },
      { piece: openPiece(flat(48, 48, BLUE)), x: 80, y: 40 },
    ]);
    const { info, at } = await decode(jpeg);
    expect([info.width, info.height]).toEqual([100, 60]);
    for (const [x, y, color] of [
      [8, 4, WHITE],
      [16, 8, RED],
      [47, 23, RED],
      [48, 23, WHITE],
      [47, 24, WHITE],
      [80, 40, BLUE],
      [99, 59, BLUE],
    ] as const) {
      expect(near(at(x, y), color), `${x},${y}: ${at(x, y)}`).toBe(true);
    }
  });

  it("refuses an uncovered canvas, an off-grid piece and a damaged file", () => {
    const piece = openPiece(flat(16, 16, RED));
    expect(() => composeJpeg(24, 16, [{ piece, x: 0, y: 0 }])).toThrow("not covered");
    expect(() => encodePiece(new Uint8Array(300), 10, 10)).toThrow("grid");
    expect(() => openPiece(flat(16, 16, RED).subarray(0, 30))).toThrow();
    expect(() => openPack(packPieces({ a: flat(8, 8, RED) }))("b")).toThrow('"b"');
  });
});

// ---- the Worker, with one-colour pieces standing in for the drawn ones -----------

const { width: cardWidth, height: cardHeight } = L.CARD;
const card = packPieces({
  card: flat(cardWidth, cardHeight, RED),
  mini: flat(L.MINI.size, L.MINI.size, BLUE),
});
const digitNames = [..."0123456789"];
const uiPack = packPieces({
  base: flat(L.WIDTH, 632, WHITE),
  ...Object.fromEntries(
    (["price", "eilat"] as const).flatMap((kind) => {
      const box = kind === "price" ? L.PRICE : L.EILAT;
      return [
        [`label-${kind}`, flat(96, L.LABEL_HEIGHT, WHITE)],
        [`${kind}-sign`, flat(box.sign, box.height, BLUE)],
        [`${kind}-,`, flat(box.comma, box.height, BLUE)],
        ...digitNames.map((d) => [`${kind}-${d}`, flat(box.digit, box.height, BLUE)] as const),
      ];
    })
  ),
  ...Object.fromEntries(
    [...digitNames, "/"].map((d) => [`note-${d}`, flat(16, L.NOTE.height, BLUE)])
  ),
  "note-parts": flat(L.NOTE.textWidth, L.NOTE.height, BLUE),
  ...Object.fromEntries(
    Array.from({ length: L.MAX_COUNT }, (_, i) => [
      `x${i + 1}`,
      flat(L.BADGE.width, L.BADGE.height, BLUE),
    ])
  ),
  ...Object.fromEntries(
    Array.from({ length: L.MAX_COUNT }, (_, i) => [
      `more${i + 1}`,
      flat(L.MINI.size, L.MINI.size, BLUE),
    ])
  ),
});

const CATALOG = {
  "cpu:a": ['Ryzen "7" <9800X3D>', 1500, 1300, "p"],
  "gpu:a": ["RTX 5080", 5000, 4300, "p"],
  "ram:a": ["32GB DDR5", 1250.4, 1100, "p"],
  "ssd:a": ["2TB SSD", 700, null, "p"],
  "psu:a": ["750W", null, null, "p"],
};
const BUILD = { cpu: ["cpu:a"], gpu: ["gpu:a"], memory: ["ram:a"] };

async function setup(build: Record<string, string[]> | null, broken: string[] = []) {
  vi.resetModules(); // the Worker keeps the catalog between requests
  const { default: worker } = await import("../worker");
  const files: Record<string, () => Response> = {
    "/": () => new Response(indexHtml, { headers: { "content-type": "text/html" } }),
    "/previews/products.txt": () => new Response(L.writeTable(CATALOG)),
    "/previews/retired.txt": () => new Response(L.writeTable({ "cpu:old": "cpu:a" })),
    "/previews/ui.bin": () => new Response(uiPack as BodyInit),
    "/previews/p.bin": () => new Response(card as BodyInit),
    "/data/site/aliases.json": () =>
      Response.json({ "cpu:old": "cpu:older", "cpu:older": "cpu:a" }),
  };
  const first = async <T>(): Promise<T | null> =>
    (build ? { build: JSON.stringify(build) } : null) as T | null;
  const statement = { bind: () => statement, first, run: async () => ({}) };
  const env = {
    LISTS_DB: { prepare: () => statement },
    ASSETS: {
      async fetch(request: Request) {
        const { pathname } = new URL(request.url);
        return broken.includes(pathname) || !files[pathname]
          ? new Response("", { status: 404 })
          : files[pathname]();
      },
    },
  } as unknown as Parameters<typeof worker.fetch>[1];
  return (path: string, method = "GET") =>
    worker.fetch(new Request(ORIGIN + path, { method }), env, { waitUntil() {} });
}

const meta = (html: string, name: string): string | undefined =>
  new RegExp(`(?:property|name)="${name}"\\s+content="([^"]*)"`).exec(html)?.[1];

describe("id tables", () => {
  it("finds whole ids only, first and last lines included", () => {
    const table = L.writeTable({ "a:1": "first", "xa:12": "middle", "b:3": ["last", null] });
    expect(["a:1", "xa:12", "b:3", "a:12", "xa:1", "b"].map((id) => L.findRow(table, id))).toEqual([
      "first",
      "middle",
      ["last", null],
      null,
      null,
      null,
    ]);
    expect(L.findRow("", "a:1")).toBeNull();
  });
});

describe("GET /list/:id", () => {
  it("describes the build in the tags chat apps read", async () => {
    const send = await setup(BUILD);
    const res = await send("/list/aB3$x9");
    const html = await res.text();
    expect(res.headers.get("cache-control")).toBe("no-cache");
    expect(res.headers.get("content-security-policy")).toContain("script-src 'self'");
    expect(meta(html, "og:title")).toBe("מפרט מחשב: ₪7,750 · באילת: ₪6,700");
    expect(meta(html, "og:description")).toBe(
      "CPU: Ryzen &quot;7&quot; &lt;9800X3D&gt;\nGPU: RTX 5080\nRAM: 32GB DDR5"
    );
    expect(meta(html, "og:url")).toBe(`${ORIGIN}/list/aB3%24x9`);
    expect(meta(html, "og:image")).toBe(`${ORIGIN}/api/preview/aB3%24x9.jpg?v=7750-6700`);
    expect(meta(html, "twitter:image")).toBe(meta(html, "og:image"));
    expect(meta(html, "twitter:card")).toBe("summary_large_image");
  });

  it("does not call a partial sum the price of the build", async () => {
    const html = await (await (await setup({ ...BUILD, psu: ["psu:a"] }))("/list/aB3xQ9")).text();
    expect(meta(html, "og:title")).toBe("מפרט מחשב");
    const eilat = await (
      await (
        await setup({ ...BUILD, storage: ["ssd:a"] })
      )("/list/aB3xQ9")
    ).text();
    expect(meta(eilat, "og:title")).toBe("מפרט מחשב: ₪8,450");
  });

  it("counts repeated parts and follows retired ids", async () => {
    const html = await (
      await (
        await setup({ cpu: ["cpu:old"], memory: ["ram:a", "ram:a"] })
      )("/list/aB3xQ9")
    ).text();
    expect(meta(html, "og:title")).toContain("₪4,001");
    expect(meta(html, "og:description")).toContain("RAM: 2× 32GB DDR5");
  });

  it.each([
    ["an unknown build", null, []],
    ["missing preview files", BUILD, ["/previews/products.txt"]],
  ])("still opens the app for %s", async (_name, build, broken) => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    const res = await (await setup(build, broken))("/list/aB3xQ9");
    expect(res.status).toBe(200);
    expect(await res.text()).toBe(indexHtml);
    log.mockRestore();
  });
});

describe("the build inside the page", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("opens without a request, and only for its own link", async () => {
    const html = await (await (await setup(BUILD))("/list/aB3xQ9")).text();
    const text = new RegExp(`id="${PAGE_BUILD_ID}">([^<]*)<`).exec(html)?.[1];
    const fetched = vi.fn(async () => Response.json({ id: "other1", build: { cpu: ["cpu:b"] } }));
    vi.stubGlobal("fetch", fetched);
    vi.stubGlobal("document", {
      getElementById: (id: string) => (id === PAGE_BUILD_ID ? { textContent: text } : null),
    });
    expect(await fetchListBuild("aB3xQ9")).toEqual(BUILD);
    expect(fetched).not.toHaveBeenCalled();
    expect(await fetchListBuild("other1")).toEqual({ cpu: ["cpu:b"] });
  });
});

describe("GET /api/preview/:id.jpg", () => {
  it("puts the three main parts in cards and the rest in small photos", async () => {
    const send = await setup({ ...BUILD, storage: ["ssd:a"] });
    const res = await send("/api/preview/aB3xQ9.jpg?v=1");
    expect(res.headers.get("content-type")).toBe("image/jpeg");
    const { info, at } = await decode(new Uint8Array(await res.arrayBuffer()));
    expect([info.width, info.height]).toEqual([L.WIDTH, L.HEIGHT]);
    for (const x of L.cardXs(3)) expect(near(at(x + 8, L.CARD.y + 8), RED)).toBe(true);
    expect(near(at(L.WIDTH - 40, L.MINI.y + 40), BLUE)).toBe(true);
    expect(near(at(L.WIDTH - 40 - L.MINI.size - L.MINI.gap, L.MINI.y + 40), WHITE)).toBe(true);
  });

  it("fits the largest build the API accepts", async () => {
    const all = (id: string) => Array<string>(16).fill(id);
    const send = await setup({
      cpu: ["cpu:a"],
      gpu: all("gpu:a"),
      memory: all("ram:a"),
      storage: all("ssd:a"),
      psu: all("psu:a"),
      extras: ["cpu:a", "gpu:a", "ram:a", "ssd:a", "gone"],
    });
    const res = await send("/api/preview/aB3xQ9.jpg");
    expect(res.status).toBe(200);
    await decode(new Uint8Array(await res.arrayBuffer()));
  });

  it("keeps a finished picture, but only under the current prices", async () => {
    const kept = new Map<string, Response>();
    const match = vi.fn(async (request: Request) => kept.get(request.url)?.clone());
    vi.stubGlobal("caches", {
      default: {
        match,
        put: async (request: Request, res: Response) => void kept.set(request.url, res),
      },
    });
    const send = await setup(BUILD);
    await send("/api/preview/aB3xQ9.jpg?v=1-1");
    const first = await send("/api/preview/aB3xQ9.jpg?v=7750-6700");
    const pictures = [...kept.keys()].filter((key) => key.includes("/api/preview/"));
    expect(pictures).toEqual([`${ORIGIN}/api/preview/aB3xQ9.jpg?v=7750-6700`]);
    const again = await send("/api/preview/aB3xQ9.jpg?v=7750-6700");
    expect(new Uint8Array(await again.arrayBuffer())).toEqual(
      new Uint8Array(await first.arrayBuffer())
    );
    vi.unstubAllGlobals();
  });

  it("answers HEAD, refuses POST", async () => {
    const send = await setup(BUILD);
    expect((await send("/api/preview/aB3xQ9.jpg", "HEAD")).status).toBe(200);
    expect((await send("/list/aB3xQ9", "HEAD")).status).toBe(200);
    expect((await send("/api/preview/aB3xQ9.jpg", "POST")).status).toBe(405);
  });

  it.each([
    ["an unknown build", null, []],
    ["a build whose parts are all gone", { cpu: ["gone"] }, []],
    ["missing preview files", BUILD, ["/previews/ui.bin"]],
  ])("falls back to the site's picture for %s", async (_name, build, broken) => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    const res = await (await setup(build, broken))("/api/preview/aB3xQ9.jpg");
    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe("/og-image.png");
    log.mockRestore();
  });
});
