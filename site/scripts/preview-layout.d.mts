export interface Amount {
  x: number;
  labelY: number;
  amountY: number;
  digit: number;
  comma: number;
  sign: number;
  height: number;
}
export const WIDTH: number;
export const HEIGHT: number;
export const CARD: { width: number; height: number; y: number; gap: number };
export const MINI: { size: number; y: number; gap: number; max: number };
export const BADGE: { width: number; height: number };
export const ROW_TOP: number;
export const PRICE: Amount;
export const EILAT: Amount & { noteY: number };
export const LABEL_HEIGHT: number;
export const NOTE: { digit: number; slash: number; textWidth: number; height: number };
export const MAX_COUNT: number;
export const PREVIEW_DIR: string;
export function cardXs(count: number): number[];
export function writeTable(rows: Record<string, unknown>): string;
export function findRow<T>(table: string, id: string): T | null;
