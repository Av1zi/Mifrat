/** Shapes shared by the Worker (stats-worker.ts), the site and the console. */

export interface PopularPart {
  id: string;
  /** Shared builds that use the part. */
  builds: number;
}

export interface PopularData {
  /** Per builder slot: builds that filled it, and its most used parts. */
  slots: Record<string, { builds: number; parts: PopularPart[] }>;
}

export interface VisitorStats {
  /** `fresh`: the visitors whose browser had never been counted before. */
  /** Newest first. */
  days: Array<{ period: string; visitors: number; fresh: number }>;
  months: Array<{ period: string; visitors: number }>;
  all: number;
  /** The week counting began: everyone in it was new, so its total is exact. */
  firstWeek: { period: string; visitors: number } | null;
}

/**
 * Owner, 2026-12-30: hidden until there is enough data. Off means no menu link,
 * no page and no public endpoint. Before turning it on: from 2026-12-30 until
 * about 2027-01-01 the builder made short links by itself, so links from those
 * days do not mean "shared on purpose". Move POPULAR_SINCE past them and
 * describe the count on the privacy page.
 */
export const POPULAR_ENABLED: boolean = false;

/** Below this many builds in a slot, a ranking would be noise. */
export const MIN_BUILDS_TO_RANK = 5;

export async function loadPopular(): Promise<PopularData> {
  const res = await fetch("/api/popular");
  if (!res.ok) throw new Error(`Failed to fetch /api/popular: ${res.status}`);
  return (await res.json()) as PopularData;
}

/** Folds retired ids into the product that replaced them, then ranks again. */
export function mergeAliases(
  parts: PopularPart[],
  successor: ReadonlyMap<string, string>
): PopularPart[] {
  const builds = new Map<string, number>();
  for (const part of parts) {
    const id = successor.get(part.id) ?? part.id;
    builds.set(id, (builds.get(id) ?? 0) + part.builds);
  }
  return [...builds]
    .map(([id, count]) => ({ id, builds: count }))
    .sort((a, b) => b.builds - a.builds || a.id.localeCompare(b.id));
}
