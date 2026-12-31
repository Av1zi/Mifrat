// Where everything sits in a build's preview picture. The build draws the pieces
// at these sizes and the Worker places them, so both read this one file.
// All numbers are pixels on the 8px grid of preview-jpeg.mjs.

export const WIDTH = 1200;
export const HEIGHT = 630;

/** The three big parts. */
export const CARD = { width: 368, height: 352, y: 112, gap: 16 };
/** The rest of the build: small photos at the end of the price row. */
export const MINI = { size: 88, y: 512, gap: 8, max: 6 };
/** "x2" over a photo. */
export const BADGE = { width: 56, height: 32 };

/** The price row: a label, the amount, and a note when some parts have no price. */
export const ROW_TOP = 480;
export const PRICE = { x: 32, labelY: 496, amountY: 528, digit: 40, comma: 16, sign: 48, height: 72 };
export const EILAT = { x: 384, labelY: 496, amountY: 536, digit: 24, comma: 8, sign: 32, height: 48, noteY: 584 };
export const LABEL_HEIGHT = 24;
export const NOTE = { digit: 16, slash: 8, textWidth: 72, height: 24 };

/** Counts that have a ready-made badge: parts of one kind, and "+9" more parts. */
export const MAX_COUNT = 16;

/** Left edges of `count` big cards, centred. */
export function cardXs(count) {
  const width = count * CARD.width + (count - 1) * CARD.gap;
  const left = Math.round((WIDTH - width) / 16) * 8;
  return Array.from({ length: count }, (_, i) => left + i * (CARD.width + CARD.gap));
}

/** Everything in the folder of generated files, under the site root. */
export const PREVIEW_DIR = "/previews";

/**
 * A table as text, one line per id. The Worker finds its few lines by searching;
 * parsing all products as JSON on every cold start would cost more CPU than the picture.
 */
export const writeTable = (rows) => `\n${Object.entries(rows).map(([id, value]) => `${id}\t${JSON.stringify(value)}\n`).join("")}`;

/** The value on an id's line, or null. */
export function findRow(table, id) {
  const at = table.indexOf(`\n${id}\t`);
  return at < 0 ? null : JSON.parse(table.slice(at + id.length + 2, table.indexOf("\n", at + 1)));
}
