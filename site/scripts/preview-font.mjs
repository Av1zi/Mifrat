// Text as outlines, read straight from the site's own font files. The build
// server's installed fonts and font settings therefore never change a preview.
import { readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";

/** The parts of a TrueType .woff that drawing plain text needs. */
function openFont(file) {
  const woff = readFileSync(file);
  if (woff.toString("latin1", 0, 4) !== "wOFF") throw new Error(`${file} is not a WOFF font`);
  const tables = {};
  for (let i = 0; i < woff.readUInt16BE(12); i++) {
    const at = 44 + i * 20;
    const [offset, packed, full] = [4, 8, 12].map((d) => woff.readUInt32BE(at + d));
    const data = woff.subarray(offset, offset + packed);
    tables[woff.toString("latin1", at, at + 4)] = packed < full ? inflateSync(data) : data;
  }
  const { head, hhea, hmtx, loca, glyf, cmap } = tables;
  const unitsPerEm = head.readUInt16BE(18);
  const longLoca = head.readInt16BE(50) === 1;
  const metrics = hhea.readUInt16BE(34);

  const glyphOf = new Map();
  for (let i = 0; i < cmap.readUInt16BE(2); i++) {
    const t = cmap.readUInt32BE(4 + i * 8 + 4);
    if (cmap.readUInt16BE(t) !== 4) continue;
    const segments = cmap.readUInt16BE(t + 6) / 2;
    for (let s = 0; s < segments; s++) {
      const end = cmap.readUInt16BE(t + 14 + s * 2);
      const start = cmap.readUInt16BE(t + 16 + (segments + s) * 2);
      const delta = cmap.readUInt16BE(t + 16 + (2 * segments + s) * 2);
      const rangeAt = t + 16 + (3 * segments + s) * 2;
      const range = cmap.readUInt16BE(rangeAt);
      for (let code = start; code <= end && code !== 0xffff; code++) {
        let glyph = code;
        if (range) glyph = cmap.readUInt16BE(rangeAt + range + (code - start) * 2);
        if (range && glyph === 0) continue;
        glyphOf.set(code, (glyph + delta) & 0xffff);
      }
    }
  }

  const locaAt = (i) => (longLoca ? loca.readUInt32BE(i * 4) : loca.readUInt16BE(i * 2) * 2);

  /** Closed contours of [x, y, onCurve] points, in font units. */
  function contours(glyph) {
    const start = locaAt(glyph);
    if (locaAt(glyph + 1) === start) return [];
    const count = glyf.readInt16BE(start);
    let at = start + 10;
    if (count < 0) {
      const out = [];
      for (let flags = 0x20; flags & 0x20; ) {
        flags = glyf.readUInt16BE(at);
        const child = glyf.readUInt16BE(at + 2);
        at += 4;
        const [dx, dy] = flags & 1 ? [glyf.readInt16BE(at), glyf.readInt16BE(at + 2)] : [glyf.readInt8(at), glyf.readInt8(at + 1)];
        at += flags & 1 ? 4 : 2;
        const f = () => glyf.readInt16BE((at += 2) - 2) / 16384;
        let [a, b, c, d] = [1, 0, 0, 1];
        if (flags & 0x08) a = d = f();
        else if (flags & 0x40) [a, d] = [f(), f()];
        else if (flags & 0x80) [a, b, c, d] = [f(), f(), f(), f()];
        for (const contour of contours(child)) out.push(contour.map(([x, y, on]) => [a * x + c * y + dx, b * x + d * y + dy, on]));
      }
      return out;
    }
    const ends = Array.from({ length: count }, (_, i) => glyf.readUInt16BE(at + i * 2));
    at += count * 2;
    at += 2 + glyf.readUInt16BE(at);
    const points = ends.at(-1) + 1;
    const flags = [];
    while (flags.length < points) {
      const flag = glyf[at++];
      flags.push(flag);
      if (flag & 8) for (let n = glyf[at++]; n > 0; n--) flags.push(flag);
    }
    const axis = (short, same) => {
      let value = 0;
      return flags.map((flag) => {
        if (flag & short) value += flag & same ? glyf[at++] : -glyf[at++];
        else if (!(flag & same)) value += glyf.readInt16BE((at += 2) - 2);
        return value;
      });
    };
    const xs = axis(2, 16);
    const ys = axis(4, 32);
    let from = 0;
    return ends.map((end) => {
      const contour = [];
      for (let i = from; i <= end; i++) contour.push([xs[i], ys[i], (flags[i] & 1) === 1]);
      from = end + 1;
      return contour;
    });
  }

  return {
    has: (code) => glyphOf.has(code),
    glyph(code) {
      const id = glyphOf.get(code);
      return { advance: hmtx.readUInt16BE(Math.min(id, metrics - 1) * 4) / unitsPerEm, contours: contours(id), scale: 1 / unitsPerEm };
    },
  };
}

const middle = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, true];

function pathOf(contour, x0, y0, scale) {
  const p = ([x, y]) => `${(x0 + x * scale).toFixed(2)} ${(y0 - y * scale).toFixed(2)}`;
  const n = contour.length;
  if (n < 2) return "";
  // Two curve points in a row have an implied point halfway between them.
  const points = contour.flatMap((point, i) => {
    const next = contour[(i + 1) % n];
    return point[2] || next[2] ? [point] : [point, middle(point, next)];
  });
  const first = points.findIndex((point) => point[2]);
  const ring = [...points.slice(first), ...points.slice(0, first), points[first]];
  let d = `M${p(ring[0])}`;
  for (let i = 1; i < ring.length; i++) d += ring[i][2] ? `L${p(ring[i])}` : `Q${p(ring[i])} ${p(ring[++i])}`;
  return `${d}Z`;
}

/** One weight, made of several files that each cover some letters. */
export function loadFont(files) {
  const fonts = files.map(openFont);
  const cache = new Map();
  const glyph = (char) => {
    if (!cache.has(char)) {
      const code = char.codePointAt(0);
      cache.set(char, fonts.find((font) => font.has(code))?.glyph(code) ?? null);
    }
    return cache.get(char);
  };
  const width = (text, size) => [...text].reduce((sum, char) => sum + (glyph(char)?.advance ?? 0) * size, 0);
  return {
    width,
    /** An SVG path. Hebrew text must come as one Hebrew-only string: it is laid out right to left. */
    path(text, x, baseline, size, fill) {
      const chars = [...text];
      if (/[\u0590-\u05ff]/.test(text)) chars.reverse();
      let d = "";
      let at = x;
      for (const char of chars) {
        const g = glyph(char);
        if (!g) continue;
        for (const contour of g.contours) d += pathOf(contour, at, baseline, size * g.scale);
        at += g.advance * size;
      }
      return `<path d="${d}" fill="${fill}"/>`;
    },
    /** Breaks at spaces into at most `lines` lines; what does not fit ends in "…". */
    wrap(text, size, maxWidth, lines) {
      const out = [""];
      for (const word of text.split(/\s+/).filter(Boolean)) {
        const joined = out.at(-1) ? `${out.at(-1)} ${word}` : word;
        if (width(joined, size) <= maxWidth || !out.at(-1)) out[out.length - 1] = joined;
        else out.push(word);
      }
      const kept = out.slice(0, lines);
      return kept.map((line, i) => {
        const cut = i === lines - 1 && out.length > lines;
        if (!cut && width(line, size) <= maxWidth) return line;
        let short = line;
        while (short && width(`${short}…`, size) > maxWidth) short = short.slice(0, -1).trimEnd();
        return `${short}…`;
      });
    },
  };
}
