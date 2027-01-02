// Helpers shared by worker.ts (public API) and ops-worker.ts (console +
// event ingest), which run in one Worker bundle. Kept free of Node APIs:
// the Worker runs without nodejs_compat (see site/wrangler.jsonc).

/** Eight lowercase hex groups without leading zeros, or null if malformed. */
export function ipv6Groups(ip: string): string[] | null {
  let addr = ip.toLowerCase();
  const zone = addr.indexOf("%");
  if (zone >= 0) addr = addr.slice(0, zone);
  const lastColon = addr.lastIndexOf(":");
  const tail = addr.slice(lastColon + 1);
  if (tail.includes(".")) {
    const octets = tail.split(".").map((o) => (/^\d{1,3}$/.test(o) ? Number(o) : NaN));
    if (octets.length !== 4 || octets.some((o) => !(o <= 255))) return null;
    addr =
      addr.slice(0, lastColon + 1) +
      ((octets[0] << 8) | octets[1]).toString(16) +
      ":" +
      ((octets[2] << 8) | octets[3]).toString(16);
  }
  const halves = addr.split("::");
  if (halves.length > 2) return null;
  const head = halves[0] ? halves[0].split(":") : [];
  const rest = halves.length === 2 && halves[1] ? halves[1].split(":") : [];
  const missing = 8 - head.length - rest.length;
  if (halves.length === 2 ? missing < 1 : missing !== 0) return null;
  const groups = [...head, ...Array<string>(halves.length === 2 ? missing : 0).fill("0"), ...rest];
  if (!groups.every((g) => /^[0-9a-f]{1,4}$/.test(g))) return null;
  return groups.map((g) => parseInt(g, 16).toString(16));
}

/**
 * IPv4 keys on the full address; IPv6 on its /64, since one host can
 * rotate through 2^64 source addresses inside a single /64.
 */
export function rateLimitKey(ip: string): string {
  return networkKey(ip, 64);
}

/**
 * IPv4 in full; IPv6 on its /48, the largest block providers commonly hand one
 * customer: 65,536 /64s, each with its own rateLimitKey.
 */
export function siteKey(ip: string): string {
  return networkKey(ip, 48);
}

function networkKey(ip: string, prefix: 48 | 64): string {
  if (!ip.includes(":")) return ip;
  const groups = ipv6Groups(ip);
  if (!groups) return ip.toLowerCase();
  if (groups.slice(0, 5).every((g) => g === "0") && groups[5] === "ffff") {
    // IPv4-mapped (::ffff:a.b.c.d): key like the plain IPv4 address.
    const hi = parseInt(groups[6], 16);
    const lo = parseInt(groups[7], 16);
    return [hi >> 8, hi & 255, lo >> 8, lo & 255].join(".");
  }
  return `${groups.slice(0, prefix / 16).join(":")}::/${prefix}`;
}

/** The body as text, or null once it exceeds `maxBytes` (never buffered whole). */
export async function readBodyCapped(request: Request, maxBytes: number): Promise<string | null> {
  if (!request.body) return "";
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > maxBytes) {
      void reader.cancel().catch(() => {});
      return null;
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder().decode(bytes);
}

interface EdgeCache {
  match(request: Request): Promise<Response | undefined>;
  put(request: Request, response: Response): Promise<void>;
}

const localTallies = new Map<string, { n: number; until: number }>();

/**
 * How often `name` happened in the current window. Kept in this isolate and in
 * Cloudflare's edge cache, which every isolate in a data centre shares, so it
 * costs no D1 write. Approximate: simultaneous requests can miss each other.
 * The name is hashed, and the entry expires with its window.
 */
export async function edgeTally(
  name: string,
  windowMs: number,
  now: number
): Promise<{ count: () => number; add: () => Promise<void> }> {
  const window = Math.floor(now / windowMs);
  const until = (window + 1) * windowMs;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`${name}|${windowMs}|${window}`));
  const key = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
  const cache = (globalThis as { caches?: { default?: EdgeCache } }).caches?.default;
  const entry = new Request(`https://tally.invalid/${key}`);
  let shared = 0;
  try {
    shared = Number(await (await cache?.match(entry))?.text()) || 0;
  } catch {
    // Cache unavailable: this isolate's own count still applies.
  }
  // Read at call time, so parallel requests in one isolate see each other.
  const count = (): number => Math.max(shared, localTallies.get(key)?.n ?? 0);
  return {
    count,
    async add() {
      const next = count() + 1;
      localTallies.set(key, { n: next, until });
      if (localTallies.size > 5000) {
        for (const [k, v] of localTallies) if (v.until <= now) localTallies.delete(k);
      }
      const maxAge = Math.max(1, Math.ceil((until - now) / 1000));
      try {
        await cache?.put(entry, new Response(String(next), { headers: { "cache-control": `max-age=${maxAge}` } }));
      } catch {
        // Same: the isolate's count stands.
      }
    },
  };
}

/** The workers.dev address has no edge cache, so limits there are weaker. */
export function isWorkersDev(url: URL): boolean {
  return url.hostname.endsWith(".workers.dev");
}
