import type { PriceHistoryFile, SiteMeta } from "../src/types";

export const RECENT_WINDOW_DAYS: number;
export const RECENT_LEAD_SNAPSHOTS: number;
export function splitMeta(meta: SiteMeta & { pid_aliases?: Record<string, string> }): {
  meta: SiteMeta;
  aliases: Record<string, string>;
};
export function recentHistory(file: PriceHistoryFile): PriceHistoryFile;
