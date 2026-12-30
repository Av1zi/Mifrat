import { readJson, writeItem } from "./storage";

const NAMES_KEY = "mifrat:part-names";
const MAX_NAMES = 80;

function readNames(): Array<[string, string]> {
  const raw = readJson<unknown>(NAMES_KEY, []);
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (e): e is [string, string] => Array.isArray(e) && typeof e[0] === "string" && typeof e[1] === "string"
  );
}

/** Keeps the names of the parts in a build, so one that leaves the catalog can still be named. Newest first. */
export function rememberPartNames(parts: Array<[id: string, name: string]>): void {
  const old = readNames();
  const known = new Map(old);
  if (parts.every(([id, name]) => known.get(id) === name)) return;
  const ids = new Set(parts.map(([id]) => id));
  const next = [...new Map(parts), ...old.filter(([id]) => !ids.has(id))].slice(0, MAX_NAMES);
  writeItem(NAMES_KEY, JSON.stringify(next));
}

export function rememberedPartName(id: string): string | null {
  return readNames().find(([known]) => known === id)?.[1] ?? null;
}

/** "mpn:psu:cp9020281" holds the maker's part number; other ids say nothing to a visitor. */
export function partNumberOf(id: string): string | null {
  return /^mpn:[^:]+:([a-z0-9-]{4,})$/i.exec(id)?.[1].toUpperCase() ?? null;
}
