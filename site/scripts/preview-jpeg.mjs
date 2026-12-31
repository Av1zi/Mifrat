// A JPEG that is put together from ready-made pieces instead of being drawn.
//
// The Worker has 10 ms of CPU per request on the free plan, too little to draw
// and compress a picture. So the build compresses every piece ahead of time
// (scripts/build-previews.mjs) and the Worker only copies bytes. That works
// because each 8x8 block is its own JPEG "restart interval": it can be decoded
// without its neighbours, so it can sit anywhere in a picture. Only the restart
// marker after it (numbered 0-7 in turn) depends on the position.
//
// Shared by the build (Node) and the Worker: no Node or DOM APIs here.

/** Every size and position is a multiple of this many pixels. */
export const CELL = 8;

const QUALITY = 88;

// Example quantisation and Huffman tables of the JPEG standard (Annex K).
const LUMA = [
  16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
  18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92, 49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
];
const CHROMA = [
  17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99, 24, 26, 56, 99, 99, 99, 99, 99, 47, 66, 99, 99, 99, 99, 99, 99,
  ...Array(32).fill(99),
];
const ZIGZAG = [
  0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
  35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
];
const hex = (text) => Uint8Array.from(text.match(/../g), (byte) => parseInt(byte, 16));
const DC_VALUES = hex("000102030405060708090a0b");
const HUFFMAN = {
  dcLuma: { counts: hex("00010501010101010100000000000000"), values: DC_VALUES },
  dcChroma: { counts: hex("00030101010101010101010000000000"), values: DC_VALUES },
  acLuma: {
    counts: hex("0002010303020403050504040000017d"),
    values: hex(
      "01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a" +
        "535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6" +
        "c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa"
    ),
  },
  acChroma: {
    counts: hex("00020102040403040705040400010277"),
    values: hex(
      "0001020311040521310612415107617113223281081442" +
        "91a1b1c109233352f0156272d10a162434e125f11718191a262728292a35363738393a434445464748494a535455565758595a636465666768696a73747576" +
        "7778797a82838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6" +
        "e7e8e9eaf2f3f4f5f6f7f8f9fa"
    ),
  },
};

const scaled = (table) => {
  const factor = 200 - QUALITY * 2;
  return table.map((v) => Math.min(255, Math.max(1, Math.floor((v * factor + 50) / 100))));
};
const LUMA_Q = scaled(LUMA);
const CHROMA_Q = scaled(CHROMA);

// ---- build side: pixels -> piece ---------------------------------------------

function codesOf({ counts, values }) {
  const codes = [];
  let code = 0;
  let at = 0;
  for (let length = 1; length <= 16; length++) {
    for (let i = 0; i < counts[length - 1]; i++) codes[values[at++]] = [code++, length];
    code <<= 1;
  }
  return codes;
}

// Scale factors of the AAN cosine transform below, folded into the quantiser.
const AAN = [1, 1.387039845, 1.306562965, 1.175875602, 1, 0.785694958, 0.5411961, 0.275899379];
const divisors = (q) => Float64Array.from(q, (v, i) => 1 / (v * AAN[i >> 3] * AAN[i & 7] * 8));

let encoder = null;
function tables() {
  const component = (q, dc, ac) => ({ scale: divisors(q), dc: codesOf(dc), ac: codesOf(ac) });
  encoder ??= [component(LUMA_Q, HUFFMAN.dcLuma, HUFFMAN.acLuma), component(CHROMA_Q, HUFFMAN.dcChroma, HUFFMAN.acChroma)];
  return encoder;
}

/** Eight values, `step` apart, through the Arai-Agui-Nakajima cosine transform. */
function transform(d, o, step) {
  const at = (i) => o + i * step;
  const s07 = d[o] + d[at(7)];
  const d07 = d[o] - d[at(7)];
  const s16 = d[at(1)] + d[at(6)];
  const d16 = d[at(1)] - d[at(6)];
  const s25 = d[at(2)] + d[at(5)];
  const d25 = d[at(2)] - d[at(5)];
  const s34 = d[at(3)] + d[at(4)];
  const d34 = d[at(3)] - d[at(4)];
  const e0 = s07 + s34;
  const e3 = s07 - s34;
  const e1 = s16 + s25;
  const e2 = s16 - s25;
  const z1 = (e2 + e3) * 0.707106781;
  d[o] = e0 + e1;
  d[at(4)] = e0 - e1;
  d[at(2)] = e3 + z1;
  d[at(6)] = e3 - z1;
  const f0 = d34 + d25;
  const f1 = d25 + d16;
  const f2 = d16 + d07;
  const z5 = (f0 - f2) * 0.382683433;
  const z2 = 0.5411961 * f0 + z5;
  const z4 = 1.306562965 * f2 + z5;
  const z3 = f1 * 0.707106781;
  const g1 = d07 + z3;
  const g2 = d07 - z3;
  d[at(5)] = g2 + z2;
  d[at(3)] = g2 - z2;
  d[at(1)] = g1 + z4;
  d[at(7)] = g1 - z4;
}

/** Bytes with JPEG's rule that a 0xff in the data is followed by 0. */
class BitWriter {
  constructor(size) {
    this.bytes = new Uint8Array(size);
    this.at = 0;
    this.bits = 0;
    this.held = 0;
  }
  put([code, length]) {
    this.bits = (this.bits << length) | code;
    this.held += length;
    while (this.held >= 8) {
      const byte = (this.bits >> (this.held - 8)) & 255;
      this.bytes[this.at++] = byte;
      if (byte === 255) this.bytes[this.at++] = 0;
      this.held -= 8;
    }
    this.bits &= (1 << this.held) - 1;
  }
  putNumber(codes, run, value) {
    const size = value === 0 ? 0 : 32 - Math.clz32(Math.abs(value));
    this.put(codes[(run << 4) | size]);
    if (size) this.put([value > 0 ? value : value + (1 << size) - 1, size]);
  }
  /** Fills the last byte with ones and leaves room for the restart marker. */
  endBlock() {
    if (this.held > 0) this.put([255 >> this.held, 8 - this.held]);
    this.bytes[this.at++] = 0xff;
    this.bytes[this.at++] = 0xd0;
  }
}

function encodeBlock(plane, { scale, dc, ac }, out) {
  for (let i = 0; i < 64; i += 8) transform(plane, i, 1);
  for (let i = 0; i < 8; i++) transform(plane, i, 8);
  out.putNumber(dc, 0, Math.round(plane[0] * scale[0]));
  let run = 0;
  for (let k = 1; k < 64; k++) {
    const at = ZIGZAG[k];
    const value = Math.round(plane[at] * scale[at]);
    if (value === 0) {
      run++;
      continue;
    }
    for (; run > 15; run -= 16) out.put(ac[0xf0]);
    out.putNumber(ac, run, value);
    run = 0;
  }
  if (run > 0) out.put(ac[0]);
}

/**
 * RGB pixels -> a piece: columns, rows, where every block starts and where the
 * last one ends (32-bit little-endian each), then the blocks themselves. The
 * Worker reads those numbers in place, without a loop over thousands of blocks.
 */
export function encodePiece(rgb, width, height) {
  if (width % CELL || height % CELL) throw new Error(`piece ${width}x${height} is not on the ${CELL}px grid`);
  const cols = width / CELL;
  const rows = height / CELL;
  const [luma, chroma] = tables();
  const starts = new Uint32Array(cols * rows + 1);
  // Far more than 8x8 pixels can need: 64 coefficients of at most 26 bits, doubled for stuffing.
  const out = new BitWriter(cols * rows * 3 * 64 * 7);
  const y = new Float64Array(64);
  const cb = new Float64Array(64);
  const cr = new Float64Array(64);
  // Most of a card is plain white: a one-colour block is encoded once and copied.
  const flat = new Map();
  for (let cell = 0; cell < cols * rows; cell++) {
    const first = (Math.floor(cell / cols) * CELL * width + (cell % cols) * CELL) * 3;
    const color = (rgb[first] << 16) | (rgb[first + 1] << 8) | rgb[first + 2];
    let isFlat = true;
    for (let i = 0; i < 64; i++) {
      const at = first + ((i >> 3) * width + (i & 7)) * 3;
      const r = rgb[at];
      const g = rgb[at + 1];
      const b = rgb[at + 2];
      if (((r << 16) | (g << 8) | b) !== color) isFlat = false;
      y[i] = 0.299 * r + 0.587 * g + 0.114 * b - 128;
      cb[i] = -0.168736 * r - 0.331264 * g + 0.5 * b;
      cr[i] = 0.5 * r - 0.418688 * g - 0.081312 * b;
    }
    const start = out.at;
    const same = isFlat ? flat.get(color) : undefined;
    if (same) {
      out.bytes.set(same, start);
      out.at += same.length;
    } else {
      encodeBlock(y, luma, out);
      encodeBlock(cb, chroma, out);
      encodeBlock(cr, chroma, out);
      out.endBlock();
      if (isFlat) flat.set(color, out.bytes.slice(start, out.at));
    }
    starts[cell + 1] = out.at;
  }
  const head = 8 + starts.length * 4;
  const piece = new Uint8Array(head + out.at);
  const view = new DataView(piece.buffer);
  view.setUint32(0, cols, true);
  view.setUint32(4, rows, true);
  starts.forEach((start, i) => view.setUint32(8 + i * 4, head + start, true));
  piece.set(out.bytes.subarray(0, out.at), head);
  return piece;
}

// ---- Worker side: pieces -> JPEG ----------------------------------------------

function segment(marker, ...parts) {
  const body = parts.flatMap((part) => (typeof part === "number" ? [part] : [...part]));
  const length = body.length + 2;
  return [0xff, marker, length >> 8, length & 255, ...body];
}

function headerBytes(width, height) {
  const zigzag = (table) => ZIGZAG.map((at) => table[at]);
  const huffman = (id, { counts, values }) => [id, ...counts, ...values];
  return Uint8Array.from([
    0xff, 0xd8,
    ...segment(0xe0, [0x4a, 0x46, 0x49, 0x46, 0, 1, 1, 0, 0, 1, 0, 1, 0, 0]),
    ...segment(0xdb, 0, zigzag(LUMA_Q), 1, zigzag(CHROMA_Q)),
    ...segment(0xc0, 8, [height >> 8, height & 255, width >> 8, width & 255], 3, [1, 0x11, 0, 2, 0x11, 1, 3, 0x11, 1]),
    ...segment(0xc4, huffman(0x00, HUFFMAN.dcLuma), huffman(0x10, HUFFMAN.acLuma), huffman(0x01, HUFFMAN.dcChroma), huffman(0x11, HUFFMAN.acChroma)),
    ...segment(0xdd, 0, 1),
    ...segment(0xda, 3, [1, 0x00, 2, 0x11, 3, 0x11], 0, 63, 0),
  ]);
}

/** Reads a piece. It must start at a multiple of 4 bytes, as packPieces() arranges. */
export function openPiece(bytes) {
  const [cols, rows] = new Uint32Array(bytes.buffer, bytes.byteOffset, 2);
  if (8 + (cols * rows + 1) * 4 > bytes.byteLength) throw new Error("damaged preview piece");
  const starts = new Uint32Array(bytes.buffer, bytes.byteOffset + 8, cols * rows + 1);
  if (starts[cols * rows] !== bytes.byteLength) throw new Error("damaged preview piece");
  return { cols, rows, starts, bytes };
}

/**
 * Places pieces on a canvas, later ones over earlier ones, and returns the JPEG.
 * The pieces must cover the whole canvas; what falls outside it is left out.
 */
export function composeJpeg(width, height, placed) {
  const cols = Math.ceil(width / CELL);
  const rows = Math.ceil(height / CELL);
  const owner = new Int16Array(cols * rows).fill(-1);
  let limit = 0;
  placed.forEach(({ piece, x, y }, index) => {
    const left = x / CELL;
    const right = Math.min(cols, left + piece.cols);
    const bottom = Math.min(rows, y / CELL + piece.rows);
    for (let row = y / CELL; row < bottom; row++) owner.fill(index, row * cols + left, row * cols + right);
    limit += piece.bytes.byteLength;
  });
  if (owner.includes(-1)) throw new Error("preview canvas is not covered");

  const header = headerBytes(width, height);
  const out = new Uint8Array(header.length + limit + 2);
  out.set(header);
  let at = header.length;
  for (let cell = 0; cell < owner.length; ) {
    const index = owner[cell];
    const rowEnd = cell - (cell % cols) + cols;
    let end = cell + 1;
    while (end < rowEnd && owner[end] === index) end++;
    const { piece, x, y } = placed[index];
    const from = (Math.floor(cell / cols) - y / CELL) * piece.cols + (cell % cols) - x / CELL;
    const start = piece.starts[from];
    out.set(piece.bytes.subarray(start, piece.starts[from + end - cell]), at);
    for (let i = 0; i < end - cell; i++) out[at + piece.starts[from + i + 1] - start - 1] = 0xd0 | ((cell + i) & 7);
    at += piece.starts[from + end - cell] - start;
    cell = end;
  }
  out[at - 1] = 0xd9; // the last block ends the picture instead of a restart
  return out.slice(0, at);
}

// ---- several pieces in one file -------------------------------------------------

const aligned = (n) => Math.ceil(n / 4) * 4;

/** { name: piece bytes } -> one file: JSON length (32-bit), JSON of [name, length], the pieces, each on a 4-byte boundary. */
export function packPieces(pieces) {
  const entries = Object.entries(pieces);
  const index = new TextEncoder().encode(JSON.stringify(entries.map(([name, bytes]) => [name, bytes.length])));
  let at = aligned(4 + index.length);
  const pack = new Uint8Array(at + entries.reduce((sum, [, bytes]) => sum + aligned(bytes.length), 0));
  new DataView(pack.buffer).setUint32(0, index.length, true);
  pack.set(index, 4);
  for (const [, bytes] of entries) {
    pack.set(bytes, at);
    at += aligned(bytes.length);
  }
  return pack;
}

/** Opens only the pieces asked for. */
export function openPack(pack) {
  const length = new DataView(pack.buffer, pack.byteOffset, pack.byteLength).getUint32(0, true);
  const where = new Map();
  let at = aligned(4 + length);
  for (const [name, size] of JSON.parse(new TextDecoder().decode(pack.subarray(4, 4 + length)))) {
    where.set(name, [at, at + size]);
    at += aligned(size);
  }
  return (name) => {
    const range = where.get(name);
    if (!range) throw new Error(`no preview piece "${name}"`);
    return openPiece(pack.subarray(...range));
  };
}
