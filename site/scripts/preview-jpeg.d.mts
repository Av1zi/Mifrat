export interface Piece {
  cols: number;
  rows: number;
  starts: Uint32Array;
  bytes: Uint8Array;
}
export interface Placed {
  piece: Piece;
  x: number;
  y: number;
}
export const CELL: number;
export function encodePiece(rgb: Uint8Array, width: number, height: number): Uint8Array;
export function openPiece(bytes: Uint8Array): Piece;
export function composeJpeg(width: number, height: number, placed: Placed[]): Uint8Array;
export function packPieces(pieces: Record<string, Uint8Array>): Uint8Array;
export function openPack(pack: Uint8Array): (name: string) => Piece;
