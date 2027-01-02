import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BuilderCtx } from "../src/views/builder/parts";
import type { BuildMap } from "../src/state";

// Regression tests for the browser findings of the 2026-11-10 security audit
// (B-1..B-6). Every module under test keeps session state, so each test
// re-imports it after vi.resetModules() and stubs the browser globals it reads.

const ORIGIN = "https://mifrat.test";
const STUBBED = ["window", "localStorage", "location", "history", "document", "fetch", "navigator"];
const saved = new Map<string, PropertyDescriptor | undefined>();

function setGlobal(key: string, value: unknown): void {
  // Node 22+ ships accessor-only `localStorage`/`location` globals: always redefine.
  Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
}

beforeEach(() => {
  for (const key of STUBBED) saved.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
  vi.resetModules();
});

afterEach(() => {
  vi.useRealTimers();
  for (const key of STUBBED) {
    const original = saved.get(key);
    if (original) Object.defineProperty(globalThis, key, original);
    else Reflect.deleteProperty(globalThis, key);
  }
});

function memStorage(seed: Record<string, string> = {}): Storage {
  const m = new Map(Object.entries(seed));
  return {
    get length() {
      return m.size;
    },
    clear: () => m.clear(),
    getItem: (k: string) => m.get(k) ?? null,
    key: (i: number) => [...m.keys()][i] ?? null,
    removeItem: (k: string) => void m.delete(k),
    setItem: (k: string, v: string) => void m.set(k, String(v)),
  };
}

interface Sent {
  method: string;
  url: string;
  headers: unknown;
  body: unknown;
}

interface Env {
  storage: Storage;
  location: { hash: string; pathname: string; origin: string; host: string; search: string };
  /** history.replaceState targets, in call order. */
  replaced: string[];
  requests: Sent[];
}

function install(
  opts: {
    storage?: Storage;
    pathname?: string;
    search?: string;
    files?: Record<string, unknown>;
  } = {}
): Env {
  const files = opts.files ?? {};
  const env: Env = {
    storage: opts.storage ?? memStorage(),
    location: {
      hash: "",
      pathname: opts.pathname ?? "/",
      origin: ORIGIN,
      host: "mifrat.test",
      search: opts.search ?? "",
    },
    replaced: [],
    requests: [],
  };
  // Delegates at call time so vi.useFakeTimers() also drives window timers.
  setGlobal("window", {
    setTimeout: (fn: () => void, ms?: number) => globalThis.setTimeout(fn, ms),
    clearTimeout: (id?: number) => globalThis.clearTimeout(id),
    setInterval: (fn: () => void, ms?: number) => globalThis.setInterval(fn, ms),
    clearInterval: (id?: number) => globalThis.clearInterval(id),
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent: () => true,
    scrollTo() {},
  });
  setGlobal("localStorage", env.storage);
  setGlobal("location", env.location);
  setGlobal("history", {
    replaceState: (_state: unknown, _title: string, url: string) => {
      env.replaced.push(url);
      const next = new URL(url, `${ORIGIN}${env.location.pathname}`);
      env.location.pathname = next.pathname;
      env.location.search = next.search;
      env.location.hash = next.hash;
    },
    pushState: (_state: unknown, _title: string, url: string) => {
      const next = new URL(url, ORIGIN);
      env.location.pathname = next.pathname;
      env.location.search = next.search;
    },
  });
  setGlobal("document", {
    activeElement: null,
    documentElement: { lang: "en", dataset: {} },
    body: { classList: { toggle() {} } },
    getElementById: () => null,
    head: { querySelector: () => ({ setAttribute() {} }) },
    addEventListener() {},
    removeEventListener() {},
  });
  setGlobal("fetch", async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    env.requests.push({ method, url, headers: init?.headers, body: init?.body });
    const reply = (status: number, body: unknown) => ({
      ok: status < 400,
      status,
      statusText: "",
      json: async () => structuredClone(body),
    });
    if (method === "POST" && url === "/api/lists")
      return reply(200, { id: `n${env.requests.length}w123`.slice(0, 6) });
    if (url in files) return reply(200, files[url]);
    return reply(404, { error: "not found" });
  });
  return env;
}

interface FakeEl {
  innerHTML: string;
  isConnected: boolean;
  hidden: boolean;
  id: string;
  clientWidth: number;
  style: Record<string, string>;
  classList: { add(): void; remove(): void; contains(): boolean };
  parentElement: { clientWidth: number };
  contains(): boolean;
  querySelector(selector: string): FakeEl | null;
  querySelectorAll(): FakeEl[];
  addEventListener(event: string, listener: () => void): void;
  click(): void;
  setAttribute(): void;
  focus(): void;
  getBoundingClientRect(): { left: number; top: number; width: number; height: number };
}

/** Records innerHTML; with `children`, hands out one child fake per selector. */
function fakeEl(children = false): FakeEl {
  const kids = new Map<string, FakeEl>();
  const listeners = new Map<string, () => void>();
  return {
    innerHTML: "",
    isConnected: true,
    hidden: true,
    id: "",
    clientWidth: 900,
    style: {},
    classList: { add() {}, remove() {}, contains: () => false },
    parentElement: { clientWidth: 940 },
    contains: () => false,
    querySelector(selector: string) {
      if (!children) return null;
      if (!kids.has(selector)) kids.set(selector, fakeEl(true));
      return kids.get(selector) ?? null;
    },
    querySelectorAll: () => [],
    addEventListener(event, listener) {
      listeners.set(event, listener);
    },
    click() {
      listeners.get("click")?.();
    },
    setAttribute() {},
    focus() {},
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 900, height: 300 }),
  };
}

function builderCtx(build: BuildMap, extra: Partial<BuilderCtx> = {}): BuilderCtx {
  return {
    container: fakeEl() as unknown as HTMLElement,
    lang: "en",
    currency: "ILS",
    build,
    parts: new Map(),
    activeListId: null,
    ownDraft: true,
    ...extra,
  };
}

const DRAFT = JSON.stringify({ cpu: ["cpu:mine"] });
const CATALOG = {
  "/data/site/cpu.json": [
    { id: "cpu:mine", category: "cpu", name: "Mine", brand: null, offers: [] },
    { id: "cpu:theirs", category: "cpu", name: "Theirs", brand: null, offers: [] },
  ],
  "/data/site/gpu.json": [
    { id: "gpu:theirs", category: "gpu", name: "Card", brand: null, offers: [] },
  ],
};

describe("B-1: opening a shared build never writes the visitor's draft", () => {
  it("refreshParts on a shared build leaves mifrat:build and the address bar alone", async () => {
    const env = install({
      storage: memStorage({ "mifrat:build": DRAFT }),
      pathname: "/list/aB3xQ9",
      files: CATALOG,
    });
    const { cleanBuild, refreshParts } = await import("../src/views/builder/parts");
    const ctx = builderCtx(cleanBuild({ cpu: ["cpu:theirs"] }), {
      activeListId: "aB3xQ9",
      ownDraft: false,
    });
    await refreshParts(ctx);
    expect(ctx.parts.get("cpu")?.[0]?.id).toBe("cpu:theirs");
    expect(env.storage.getItem("mifrat:build")).toBe(DRAFT);
    expect(env.replaced).toEqual([]);
  });

  it("the first edit makes it the visitor's draft and leaves the /list path; later refreshes persist", async () => {
    const env = install({
      storage: memStorage({ "mifrat:build": DRAFT }),
      pathname: "/list/aB3xQ9",
      files: CATALOG,
    });
    const { cleanBuild, persist, refreshParts } = await import("../src/views/builder/parts");
    const { removeFromBuild } = await import("../src/state");
    const ctx = builderCtx(cleanBuild({ cpu: ["cpu:theirs"], gpu: ["gpu:theirs"] }), {
      activeListId: "aB3xQ9",
      ownDraft: false,
    });
    await refreshParts(ctx);

    removeFromBuild(ctx.build, "gpu", "gpu:theirs");
    persist(ctx);
    expect(JSON.parse(env.storage.getItem("mifrat:build") ?? "null")).toEqual({
      cpu: ["cpu:theirs"],
    });
    expect(env.replaced).toEqual(["/build?cpu=cpu%3Atheirs"]);
    expect(env.location.pathname).toBe("/build");
    expect(ctx.ownDraft).toBe(true);
    expect(ctx.activeListId).toBeNull();

    env.storage.removeItem("mifrat:build");
    await refreshParts(ctx);
    expect(JSON.parse(env.storage.getItem("mifrat:build") ?? "null")).toEqual({
      cpu: ["cpu:theirs"],
    });
  });

  it("keeps a part another tab added while this one was loading", async () => {
    const env = install({ storage: memStorage({ "mifrat:build": DRAFT }), files: CATALOG });
    const { cleanBuild, refreshParts } = await import("../src/views/builder/parts");
    const { getStoredBuild } = await import("../src/state");
    const ctx = builderCtx(cleanBuild(getStoredBuild()));
    const loading = refreshParts(ctx);
    const both = { cpu: ["cpu:mine"], gpu: ["gpu:theirs"] };
    env.storage.setItem("mifrat:build", JSON.stringify(both));
    await loading;
    expect(JSON.parse(env.storage.getItem("mifrat:build") ?? "null")).toEqual(both);
    expect(ctx.parts.get("gpu")?.[0]?.id).toBe("gpu:theirs");
  });

  it("removes a part from the newest draft, not from the one it was drawn with", async () => {
    const env = install({ storage: memStorage({ "mifrat:build": DRAFT }), files: CATALOG });
    const { refreshParts, takeNewerDraft } = await import("../src/views/builder/parts");
    const ctx = builderCtx({ cpu: ["cpu:mine"] });
    await refreshParts(ctx);
    expect(takeNewerDraft(ctx)).toBe(false);
    env.storage.setItem("mifrat:build", JSON.stringify({ gpu: ["gpu:theirs"] }));
    expect(takeNewerDraft(ctx)).toBe(true);
    expect(ctx.build).toEqual({ gpu: ["gpu:theirs"] });
  });

  it("a builder the visitor already left writes nothing", async () => {
    const env = install({ storage: memStorage({ "mifrat:build": DRAFT }), files: CATALOG });
    const { renderBuilder } = await import("../src/views/builder");
    const container = fakeEl();
    const loading = renderBuilder(container as unknown as HTMLElement, "en", "ILS", null, null);
    container.isConnected = false;
    await loading;
    expect(env.replaced).toEqual([]);
    expect(container.innerHTML).not.toContain("Mine");
  });

  it("preserves the draft when the category download fails", async () => {
    const env = install({ storage: memStorage({ "mifrat:build": DRAFT }), files: {} });
    const { refreshParts } = await import("../src/views/builder/parts");
    await expect(refreshParts(builderCtx({ cpu: ["cpu:mine"] }))).rejects.toThrow();
    expect(env.storage.getItem("mifrat:build")).toBe(DRAFT);
  });

  it("global search finds a manufacturer part number absent from the display name", async () => {
    install({
      files: {
        "/data/site/index.json": [
          ["manual:cpu:1", "cpu", 918, "Intel", "Core i5 Tray", null, "CM8071504821014"],
        ],
      },
    });
    const { searchIndex } = await import("../src/search");
    expect((await searchIndex("en", "CM8071504821014")).map((row) => row[0])).toEqual([
      "manual:cpu:1",
    ]);
  });

  it("the stored draft retains unavailable ids and marks partial pricing", async () => {
    const env = install({
      storage: memStorage({
        "mifrat:build": JSON.stringify({ cpu: ["cpu:gone"], gpu: ["gpu:theirs"] }),
      }),
      files: { ...CATALOG, "/data/site/aliases.json": {} },
    });
    const { cleanBuild, refreshParts } = await import("../src/views/builder/parts");
    const { getStoredBuild } = await import("../src/state");
    const ctx = builderCtx(cleanBuild(getStoredBuild()));
    await refreshParts(ctx);
    expect(JSON.parse(env.storage.getItem("mifrat:build") ?? "null")).toEqual({
      cpu: ["cpu:gone"],
      gpu: ["gpu:theirs"],
    });
    expect(ctx.parts.get("cpu")?.[0]?.unavailable).toBe(true);
    const { buildPricing } = await import("../src/views/builder/parts");
    expect(buildPricing(ctx).incomplete).toBe(true);
  });

  it("keeps an unavailable shared selection without changing the visitor's draft", async () => {
    const env = install({
      storage: memStorage({ "mifrat:build": DRAFT }),
      pathname: "/list/aB3xQ9",
      files: { ...CATALOG, "/data/site/aliases.json": {} },
    });
    const { cleanBuild, refreshParts, exportLines } = await import("../src/views/builder/parts");
    const { slotsMarkup } = await import("../src/views/builder/slots");
    const ctx = builderCtx(cleanBuild({ cpu: ["cpu:gone"], gpu: ["gpu:theirs"] }), {
      activeListId: "aB3xQ9",
      ownDraft: false,
    });
    await refreshParts(ctx);
    expect(ctx.build.cpu).toEqual(["cpu:gone"]);
    expect(slotsMarkup(ctx).value).toContain("Part currently unavailable");
    expect(exportLines(ctx, "text")).toContain("Part currently unavailable");
    const pasted = exportLines(ctx, "text", "https://mifrat.me/list/aB3xQ9");
    expect(pasted.endsWith("https://mifrat.me/list/aB3xQ9")).toBe(true);
    expect(env.storage.getItem("mifrat:build")).toBe(DRAFT);
    expect(env.replaced).toEqual([]);
  });

  it("/build? links are view-only too", async () => {
    const env = install({
      storage: memStorage({ "mifrat:build": DRAFT }),
      pathname: "/build",
      search: "?cpu=cpu:theirs",
      files: CATALOG,
    });
    vi.useFakeTimers();
    const { renderBuilder } = await import("../src/views/builder");
    const { parseRoute } = await import("../src/state");
    const route = parseRoute();
    if (route.view !== "build") throw new Error(`unexpected route ${route.view}`);
    const container = fakeEl();
    await renderBuilder(
      container as unknown as HTMLElement,
      "en",
      "ILS",
      route.shared,
      route.listId
    );
    expect(container.innerHTML).toContain("Theirs");
    expect(env.storage.getItem("mifrat:build")).toBe(DRAFT);
    expect(env.replaced).toEqual([]);
  });

  it("a /list link renders without touching the draft and reuses its own short link (no POST)", async () => {
    const env = install({
      storage: memStorage({ "mifrat:build": DRAFT }),
      pathname: "/list/aB3xQ9",
      files: { ...CATALOG, "/api/lists/aB3xQ9": { build: { cpu: ["cpu:theirs"] } } },
    });
    vi.useFakeTimers();
    const { renderListRoute } = await import("../src/views/builder");
    const container = fakeEl();
    await renderListRoute(container as unknown as HTMLElement, "en", "ILS", "aB3xQ9");
    await vi.advanceTimersByTimeAsync(2000);
    expect(container.innerHTML).toContain(`value="${ORIGIN}/list/aB3xQ9"`);
    expect(env.storage.getItem("mifrat:build")).toBe(DRAFT);
    expect(env.replaced).toEqual([]);
    expect(env.requests.filter((r) => r.method === "POST")).toEqual([]);
  });

  it("calls a link broken only when the server says it does not exist", async () => {
    install({ pathname: "/list/aB3xQ9" });
    const { renderListRoute } = await import("../src/views/builder");
    const open = async (status: number): Promise<string> => {
      setGlobal("fetch", async () => ({
        ok: false,
        status,
        statusText: "",
        json: async () => ({}),
      }));
      const container = fakeEl();
      await renderListRoute(container as unknown as HTMLElement, "en", "ILS", "aB3xQ9");
      return container.innerHTML;
    };
    expect(await open(404)).toContain("broken__main");
    for (const status of [429, 500, 503]) {
      const page = await open(status);
      expect(page).toContain('data-action="reload"');
      expect(page).not.toContain("broken__main");
    }
  });

  it("a slot pick started from a shared build applies to it, not to the draft", async () => {
    const env = install({ storage: memStorage({ "mifrat:build": DRAFT }) });
    const state = await import("../src/state");
    const { BUILD_SLOTS } = await import("../src/build");
    const { addPickedPart } = await import("../src/views/category/picker");

    state.setOpenSharedBuild({ cpu: ["cpu:theirs"] });
    const base = state.getPickBaseBuild();
    base.cpu?.push("cpu:extra");
    expect(state.getPickBaseBuild()).toEqual({ cpu: ["cpu:theirs"] });
    expect(env.storage.getItem("mifrat:build")).toBe(DRAFT);

    const ctx = {
      pickSlot: BUILD_SLOTS.find((s) => s.id === "gpu"),
      container: fakeEl(),
      lang: "en",
    };
    addPickedPart(ctx as never, { id: "gpu:theirs", category: "gpu" } as never);
    expect(JSON.parse(env.storage.getItem("mifrat:build") ?? "null")).toEqual({
      cpu: ["cpu:theirs"],
      gpu: ["gpu:theirs"],
    });
    expect(env.location.pathname + env.location.search).toBe(
      "/build?cpu=cpu%3Atheirs&gpu=gpu%3Atheirs"
    );
    // Once the draft is written, picks are based on it again.
    expect(state.getPickBaseBuild()).toEqual({ cpu: ["cpu:theirs"], gpu: ["gpu:theirs"] });
  });
});

describe("B-2: price-history SVG sink", () => {
  it("escapes hostile date labels", async () => {
    install({
      files: {
        "/data/site/history/cpu.json": {
          dates: [`<a href="//evil.example">x</a>`, "2026-11-01", "<foreignObject>"],
          timestamps: [],
          "cpu:x": { v: { tms: [100, 120, 110] } },
        },
      },
    });
    const { renderPriceHistory } = await import("../src/views/product/history");
    const host = fakeEl(true);
    await renderPriceHistory(host as unknown as HTMLElement, "en", "ILS", "cpu", "cpu:x");
    const svg = host.querySelector(".ph-chart")?.innerHTML ?? "";
    expect(svg).toContain("ph-line");
    expect(svg).not.toContain("<a ");
    expect(svg).not.toContain("<foreignObject>");
    expect(svg).toContain("&lt;foreignObject&gt;");
  });

  it("non-string dates still draw the chart", async () => {
    install({
      files: {
        "/data/site/history/gpu.json": {
          dates: [{}, "x", 7],
          timestamps: [],
          "gpu:y": { v: { tms: [1, 2, 3] } },
        },
      },
    });
    const { renderPriceHistory } = await import("../src/views/product/history");
    const host = fakeEl(true);
    await expect(
      renderPriceHistory(host as unknown as HTMLElement, "en", "ILS", "gpu", "gpu:y")
    ).resolves.toBeUndefined();
    expect(host.querySelector(".ph-chart")?.innerHTML).toContain("ph-line");
  });
});

describe("B-3: blocked or full site storage", () => {
  function blockStorage(): void {
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      get() {
        throw new DOMException("Access is denied for this document.", "SecurityError");
      },
    });
  }

  it("state getters fall back instead of throwing, and writes last the session", async () => {
    install();
    blockStorage();
    const state = await import("../src/state");
    const storage = await import("../src/storage");
    expect(state.getLang()).toBe("he");
    expect(state.getCurrency()).toBe("ILS");
    expect(state.getListView()).toBe("table");
    expect(state.getStoredBuild()).toEqual({});
    expect(storage.readJson("mifrat:saved", [])).toEqual([]);

    state.setLang("en");
    state.setStoredBuild({ cpu: ["cpu:a"] });
    storage.writeJson("mifrat:saved", [{ id: "a" }]);
    expect(state.getLang()).toBe("en");
    expect(state.getStoredBuild()).toEqual({ cpu: ["cpu:a"] });
    expect(storage.readJson("mifrat:saved", [])).toEqual([{ id: "a" }]);
  });

  it("the FX rate still loads, and an out-of-range cached rate is ignored", async () => {
    const endpoint = "https://api.frankfurter.dev/v1/latest?base=ILS&symbols=USD";
    const env = install({ files: { [endpoint]: { rates: { USD: 0.25 } } } });
    blockStorage();
    const fx = await import("../src/format");
    expect(await fx.ensureFxRate()).toBe(true);
    expect(await fx.ensureFxRate()).toBe(false);
    expect(fx.formatPrice(400, "USD", "en")).toBe("$100");

    vi.resetModules();
    const today = new Date().toISOString().slice(0, 10);
    setGlobal(
      "localStorage",
      memStorage({ "mifrat:fx:ils-usd": `{"date":"${today}","rate":1e400}` })
    );
    const fresh = await import("../src/format");
    await fresh.ensureFxRate();
    expect(fresh.formatPrice(400, "USD", "en")).toBe("$100");
    expect(env.requests.filter((r) => r.url === endpoint)).toHaveLength(2);
  });

  it("a failed write is kept in memory only until storage works again", async () => {
    const backing = memStorage();
    let full = true;
    const quota = {
      ...backing,
      getItem: (k: string) => backing.getItem(k),
      setItem: (k: string, v: string) => {
        if (full) throw new DOMException("full", "QuotaExceededError");
        backing.setItem(k, v);
      },
    } as Storage;
    install({ storage: quota });
    const storage = await import("../src/storage");
    storage.writeItem("mifrat:view", "cards");
    expect(storage.readItem("mifrat:view")).toBe("cards");
    full = false;
    storage.writeItem("mifrat:view", "table");
    // Another tab writes: this tab must see it, not a stale memory copy.
    backing.setItem("mifrat:view", "cards");
    expect(storage.readItem("mifrat:view")).toBe("cards");
  });
});

describe("a build is called saved only when the browser kept it", () => {
  it("reports a full storage, and saves once there is room", async () => {
    const backing = memStorage();
    let full = true;
    install({
      storage: {
        ...backing,
        getItem: (k: string) => backing.getItem(k),
        setItem: (k: string, v: string) => {
          if (full) throw new DOMException("full", "QuotaExceededError");
          backing.setItem(k, v);
        },
      } as Storage,
    });
    const { isBuildSaved, saveBuild } = await import("../src/savedBuilds");
    const { bindShare, shareCard } = await import("../src/views/builder/share");
    const root = fakeEl(true);
    const ctx = builderCtx({ cpu: ["cpu:a"] }, { container: root as unknown as HTMLElement });
    bindShare(ctx);
    const press = root.querySelector('[data-role="save-build"]')!;
    press.click();
    const noted = root.querySelector('[data-role="share-note"]') as unknown as {
      textContent?: string;
    };
    expect(noted.textContent).toContain("was not saved");
    expect(press.innerHTML).not.toContain("Saved");
    expect(shareCard(ctx).value).not.toContain("is-done");
    expect(saveBuild(ctx.build)).toBe(false);
    full = false;
    press.click();
    expect(press.innerHTML).toContain("Saved");
    expect(isBuildSaved(ctx.build)).toBe(true);
    expect(JSON.parse(backing.getItem("mifrat:builds") ?? "[]")).toHaveLength(1);
  });
});

describe("B-4: stored part refs are fully typed", () => {
  it("drops compare entries whose brand or thumb is not text", async () => {
    install({
      storage: memStorage({
        "mifrat:compare": JSON.stringify({
          category: "cpu",
          items: [
            { id: "cpu:a", category: "cpu", name: "A", brand: 5 },
            { id: "cpu:b", category: "cpu", name: "B", thumb: {} },
            { id: "cpu:c", category: "cpu", name: "C", brand: "AMD", thumb: null },
            { id: "cpu:d", category: "cpu", name: "D" },
          ],
        }),
      }),
    });
    const { getCompare } = await import("../src/compare");
    const { initialsOf } = await import("../src/ui/thumb");
    const items = getCompare().items;
    expect(items.map((p) => p.id)).toEqual(["cpu:c", "cpu:d"]);
    for (const p of items) expect(() => initialsOf(p.brand, p.name)).not.toThrow();
  });
});

describe("B-6: a build gets a short link only when asked, stored once", () => {
  const posts = (env: Env): Sent[] => env.requests.filter((r) => r.method === "POST");
  const load = () => import("../src/views/builder/share");
  const shareCtx = (build: BuildMap) => {
    const root = fakeEl(true);
    return {
      ctx: builderCtx(build, { container: root as unknown as HTMLElement }),
      field: () => root.querySelector('[data-role="share-link"]') as unknown as { value?: string },
      leave: () => (root.querySelector('[data-role="share-link"]')!.isConnected = false),
      copy: () => root.querySelector('[data-role="copy-link"]')!.click(),
      label: () => root.querySelector('[data-role="copy-link"]')!.innerHTML,
      exportText: () => root.querySelector('[data-role="export-text"]')!.click(),
    };
  };

  it("sends nothing until asked, then one POST for the build on the page", async () => {
    const env = install();
    setGlobal("navigator", { clipboard: { writeText: vi.fn(async (_text: string) => {}) } });
    vi.useFakeTimers();
    const { bindShare, shareCard } = await load();
    const build = shareCtx({ cpu: ["cpu:a"], gpu: ["gpu:b"] });
    expect(shareCard(build.ctx).value).toContain("Create link");
    bindShare(build.ctx);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(posts(env)).toEqual([]);
    build.copy();
    await vi.advanceTimersByTimeAsync(2000);
    expect(posts(env)).toHaveLength(1);
    expect(posts(env)[0]).toMatchObject({
      url: "/api/lists",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ cpu: ["cpu:a"], gpu: ["gpu:b"] }),
    });
    expect(build.field().value).toContain("/list/");
    expect(build.label()).toContain("Copy link");
  });

  it("exporting the build makes its link and puts it in the text", async () => {
    const env = install();
    const writeText = vi.fn(async (_text: string) => {});
    setGlobal("navigator", { clipboard: { writeText } });
    vi.useFakeTimers();
    const { bindShare } = await load();
    const build = shareCtx({ cpu: ["cpu:a"] });
    bindShare(build.ctx);
    build.exportText();
    await vi.advanceTimersByTimeAsync(0);
    expect(posts(env)).toHaveLength(1);
    expect(writeText.mock.calls[0][0]).toContain("/list/");
    expect(build.label()).toContain("Copy link");
  });

  it("the same build is never POSTed twice", async () => {
    const env = install();
    const writeText = vi.fn(async (_text: string) => {});
    setGlobal("navigator", { clipboard: { writeText } });
    vi.useFakeTimers();
    const { bindShare } = await load();
    const first = shareCtx({ cpu: ["cpu:a"], gpu: ["gpu:b"] });
    const again = shareCtx({ gpu: ["gpu:b"], cpu: ["cpu:a"] });
    bindShare(first.ctx);
    first.copy();
    bindShare(again.ctx);
    again.copy();
    await vi.advanceTimersByTimeAsync(5000);
    expect(posts(env)).toHaveLength(1);
    expect(writeText).toHaveBeenCalledTimes(2);
    expect(writeText.mock.calls[0][0]).toContain("/list/");
  });

  it("falls back to the full link when the server cannot store the build", async () => {
    install();
    const writeText = vi.fn(async (_text: string) => {});
    setGlobal("navigator", { clipboard: { writeText } });
    setGlobal("fetch", async () => ({
      ok: false,
      status: 429,
      statusText: "",
      json: async () => ({}),
    }));
    vi.useFakeTimers();
    const { bindShare } = await load();
    const ctx = shareCtx({ cpu: ["cpu:a"] });
    bindShare(ctx.ctx);
    ctx.copy();
    await vi.advanceTimersByTimeAsync(0);
    expect(ctx.field().value).toContain("/build?");
    expect(writeText.mock.calls[0][0]).toContain("/build?");
  });

  it("shows Loading at the limit, copies the long link meanwhile, then gets the short one", async () => {
    install();
    let posts = 0;
    let limited = true;
    setGlobal("matchMedia", () => ({ matches: false }));
    setGlobal("fetch", async () => {
      posts++;
      return limited
        ? { ok: false, status: 429, headers: new Headers({ "retry-after": "60" }) }
        : { ok: true, status: 201, json: async () => ({ id: "aB3xQ9" }) };
    });
    const writeText = vi.fn(async (_text: string) => {});
    setGlobal("navigator", { clipboard: { writeText } });
    vi.useFakeTimers();
    const { bindShare } = await load();
    const ctx = shareCtx({ cpu: ["cpu:a"] });
    const field = ctx.field() as { value?: string; placeholder?: string };
    bindShare(ctx.ctx);
    ctx.copy();
    await vi.advanceTimersByTimeAsync(0);
    const seen: (string | undefined)[] = [];
    for (let i = 0; i < 6; i++) {
      seen.push(field.placeholder);
      await vi.advanceTimersByTimeAsync(400);
    }
    const word = seen[0]!;
    expect(seen).toEqual([word, `${word}.`, `${word}..`, `${word}...`, `${word}....`, word]);
    expect(writeText.mock.calls[0][0]).toContain("/build?");
    expect(field.value ?? "").toBe("");
    expect(posts).toBe(1);
    limited = false;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(posts).toBe(2);
    expect(field.value).toContain("/list/aB3xQ9");
  });

  it("an empty build never POSTs", async () => {
    const env = install();
    vi.useFakeTimers();
    const { bindShare, shareCard } = await load();
    const empty = shareCtx({}).ctx;
    expect(shareCard(empty).value).toMatch(/data-role="copy-link"[^>]* disabled/);
    bindShare(empty);
    await vi.advanceTimersByTimeAsync(5000);
    expect(posts(env)).toEqual([]);
  });

  it("a build opened from its short link is not POSTed again", async () => {
    const env = install();
    vi.useFakeTimers();
    const { bindShare, rememberShortLink, shareCard } = await load();
    rememberShortLink({ cpu: ["cpu:a"] }, "aB3xQ9");
    const shared = shareCtx({ cpu: ["cpu:a", "cpu:a"] }).ctx;
    expect(shareCard(shared).value).toContain("/list/aB3xQ9");
    bindShare(shared);
    await vi.advanceTimersByTimeAsync(5000);
    expect(posts(env)).toEqual([]);
  });
});

describe("2026-12-10 edge audit: transient failures must not poison session caches", () => {
  it("loadMeta and loadQa retry after a failed first fetch", async () => {
    const files: Record<string, unknown> = {};
    install({ files });
    const api = await import("../src/api");
    await expect(api.loadMeta()).rejects.toThrow();
    await expect(api.loadQa()).rejects.toThrow();
    files["/data/site/meta.json"] = { generated_at: "2026-12-10" };
    files["/admin/data/qa.json"] = { cases: [] };
    await expect(api.loadMeta()).resolves.toEqual({ generated_at: "2026-12-10" });
    await expect(api.loadQa()).resolves.toEqual({ cases: [] });
    files["/admin/data/qa.json"] = { cases: [{ kind: "spec_conflict" }] };
    await expect(api.loadQa()).resolves.toEqual({ cases: [{ kind: "spec_conflict" }] });
  });

  it("keeps the review bucket out of public categories and search", async () => {
    install({
      files: {
        "/data/site/meta.json": {
          categories: [
            { id: "cpu", count: 1 },
            { id: "other", count: 2 },
          ],
        },
        "/data/site/index.json": [
          ["cpu:a", "cpu", 100, "AMD", "Ryzen"],
          ["other:b", "other", null, "Supermicro", "Barebone"],
        ],
      },
    });
    const api = await import("../src/api");
    expect((await api.loadMeta()).categories.map((c) => c.id)).toEqual(["cpu"]);
    expect((await api.loadIndex()).map((row) => row[0])).toEqual(["cpu:a"]);
  });

  it("loadSpecReport retries after an absent first fetch", async () => {
    const files: Record<string, unknown> = {};
    install({ files });
    const api = await import("../src/api");
    await expect(api.loadSpecReport()).resolves.toBeNull();
    files["/admin/data/spec_report.json"] = { generated_at: "2026-12-10" };
    await expect(api.loadSpecReport()).resolves.toEqual({ generated_at: "2026-12-10" });
    files["/admin/data/spec_report.json"] = { generated_at: "2026-12-11" };
    await expect(api.loadSpecReport()).resolves.toEqual({ generated_at: "2026-12-11" });
  });

  it("loadSignals retries when the history file appears later", async () => {
    const files: Record<string, unknown> = {};
    install({ files });
    const { loadSignals } = await import("../src/signals");
    expect((await loadSignals("cpu")).size).toBe(0);
    const dates = Array.from({ length: 30 }, (_, i) => `2026-11-${String(i + 1).padStart(2, "0")}`);
    files["/data/site/history/recent/cpu.json"] = {
      dates,
      "cpu:drop": { v: { tms: [...Array(29).fill(200), 100] } },
    };
    const signals = await loadSignals("cpu");
    expect(signals.get("cpu:drop")?.current).toBe(100);
  });

  it("alias resolution gives up (null) on a cycle or an over-long chain, but resolves a normal chain", async () => {
    const aliases: Record<string, string> = { ok1: "ok2", ok2: "live" };
    for (let i = 0; i < 10; i++) aliases[`a${i}`] = `a${i + 1}`;
    Object.assign(aliases, { cyc1: "cyc2", cyc2: "cyc3", cyc3: "cyc2" });
    install({ files: { "/data/site/aliases.json": aliases } });
    const { resolveProductAlias } = await import("../src/api");
    await expect(resolveProductAlias("ok1")).resolves.toBe("live");
    await expect(resolveProductAlias("cyc1")).resolves.toBeNull();
    await expect(resolveProductAlias("a0")).resolves.toBeNull();
  });

  it.each([true, false])(
    "redirects a reclassified product link with its old category present=%s",
    async (hasCategory) => {
      const env = install({
        pathname: "/p/other/retired",
        search: "?pick=cooler",
        files: {
          "/data/site/aliases.json": { retired: "successor" },
          "/data/site/index.json": [["successor", "cpu_cooler"]],
          ...(hasCategory ? { "/data/site/other.json": [] } : {}),
        },
      });
      const { renderProduct } = await import("../src/views/product");
      await renderProduct(fakeEl() as unknown as HTMLElement, "en", "ILS", "other", "retired");
      expect(env.location.pathname + env.location.search).toBe(
        "/p/cpu_cooler/successor?pick=cooler"
      );
    }
  );

  it("a price-drop signal does not depend on JSON vendor key order when vendors tie", async () => {
    install();
    const { computeSignals } = await import("../src/signals");
    const dates = Array.from({ length: 30 }, (_, i) => `2026-11-${String(i + 1).padStart(2, "0")}`);
    const seriesA = [...Array(30).fill(100)];
    const seriesB = [...Array(29).fill(200), 100];
    for (const v of [
      { a: seriesA, b: seriesB },
      { b: seriesB, a: seriesA },
    ]) {
      const file = { dates, "cpu:x": { v } };
      const signal = computeSignals(file).get("cpu:x");
      expect(signal?.current).toBe(100);
      expect(signal?.dropPct).toBe(50);
    }
  });

  it("formatPrice renders non-positive and non-finite prices as unavailable, never ₪0/₪NaN", async () => {
    install();
    const { formatPrice } = await import("../src/format");
    for (const bad of [0, -100, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(formatPrice(bad, "ILS", "en")).toBe("Price unavailable");
      expect(formatPrice(bad, "ILS", "he")).toBe("מחיר לא זמין");
    }
    expect(formatPrice(100, "ILS", "en")).toContain("100");
  });

  it("getCompare deduplicates stored items by id", async () => {
    const ref = (id: string) => ({ id, category: "cpu", name: id, brand: "AMD", thumb: null });
    install({
      storage: memStorage({
        "mifrat:compare": JSON.stringify({
          category: "cpu",
          items: [ref("cpu:a"), ref("cpu:a"), ref("cpu:b"), ref("cpu:b")],
        }),
      }),
    });
    const { getCompare } = await import("../src/compare");
    expect(getCompare().items.map((p) => p.id)).toEqual(["cpu:a", "cpu:b"]);
  });
});
