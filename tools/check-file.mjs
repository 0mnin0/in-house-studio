// Shows what a finished picture or video says about how it was made, and can write a clean copy.
// Many local tools store the full prompt and the whole setup inside every file.
// The clean copy keeps picture and sound exactly as they are. Node >= 20, no dependencies.
// Usage: node check-file.mjs <file> [clean copy]
import { pathToFileURL } from 'node:url';
import { readFile, writeFile } from 'node:fs/promises';
import { inflateSync } from 'node:zlib';

const SETUP = /"class_type"|"inputs"\s*:|KSampler|"nodes"\s*:\s*\[|Negative prompt:|\bSteps: \d+|\bCFG scale:|\bSampler:|invokeai|sd-metadata/i;
const KEYS = /^(prompt|workflow|parameters|negative_?prompt|generation_?data|dream|invokeai_\w+|sd-metadata)$/i;
const isSetup = (key, text) => KEYS.test(key) || SETUP.test(text);
const latin = (b) => b.toString('latin1');

function item(where, key, buf) {
  let text = buf.toString('utf8');
  // EXIF comments may be stored with two bytes per letter
  if ((text.match(/\0/g)?.length ?? 0) > text.length / 4) text = buf.toString('utf16le').includes('"') || /[a-z]{4}/i.test(buf.toString('utf16le')) ? buf.toString('utf16le') : Buffer.from(buf).swap16().toString('utf16le');
  text = text.replace(/\0+/g, ' ').trim();
  const readable = text.search(/[\x20-\x7e\u00a0-\u024f]{8}/);           // EXIF starts with a few bytes that are not text
  if (readable > 0) text = text.slice(readable).trim();
  const mark = buf.indexOf('UNICODE\0', 0, 'latin1');                     // the way many programs store the prompt in EXIF
  if (mark >= 0) {
    const c = Buffer.from(buf.subarray(mark + 8, buf.length - ((buf.length - mark) % 2)));
    const comment = (c[0] === 0 ? c.swap16() : c).toString('utf16le').replace(/\0+/g, ' ').trim();
    if (SETUP.test(comment)) text = comment;
  }
  return { where, key, characters: text.length, setup: isSetup(key, text), text };
}

const PNG = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
// Parts of a PNG that hold picture, colour or movement. Everything else is read as possible text,
// because some tools use parts of their own that ordinary viewers never show.
const PNG_PICTURE = new Set('IHDR PLTE IDAT IEND tRNS gAMA cHRM sRGB iCCP cICP mDCV cLLI sBIT bKGD hIST pHYs sPLT tIME acTL fcTL fdAT caBX'.split(' '));
function png(b) {
  const items = [], keep = [b.subarray(0, 8)];
  for (let p = 8; p + 12 <= b.length;) {
    const n = b.readUInt32BE(p), type = latin(b.subarray(p + 4, p + 8)), data = b.subarray(p + 8, p + 8 + n), whole = b.subarray(p, p + 12 + n);
    let it;
    if (type === 'tEXt' || type === 'zTXt' || type === 'iTXt') {
      const z = data.indexOf(0), key = latin(data.subarray(0, z));
      let body = data.subarray(z + 1);
      try {
        if (type === 'zTXt') body = inflateSync(body.subarray(1));
        if (type === 'iTXt') { const packed = body[0] === 1; let q = 2; q = body.indexOf(0, q) + 1; q = body.indexOf(0, q) + 1; body = packed ? inflateSync(body.subarray(q)) : body.subarray(q); }
      } catch { /* unreadable text is reported with its length only */ }
      it = item(type, key, body);
    } else if (type === 'eXIf') it = item(type, 'EXIF', data);
    else if (!PNG_PICTURE.has(type)) {
      const z = data.indexOf(0), named = z > 0 && z < 80;
      const x = item(`hidden part "${type}"`, named ? latin(data.subarray(0, z)) : type, named ? data.subarray(z + 1) : data);
      if (x.setup) it = x;
    }
    if (it) items.push(it);
    if (!it?.setup) keep.push(whole);
    p += 12 + n;
    if (type === 'IEND') break;
  }
  return { items, clean: () => Buffer.concat(keep) };
}

function jpeg(b) {
  const items = [], keep = [b.subarray(0, 2)];
  let p = 2;
  while (p + 4 <= b.length && b[p] === 0xff && b[p + 1] !== 0xda) {
    const n = b.readUInt16BE(p + 2), mark = b[p + 1], data = b.subarray(p + 4, p + 2 + n);
    let it;
    if (mark === 0xfe) it = item('comment', 'comment', data);
    else if (mark === 0xe1 && latin(data.subarray(0, 4)) === 'Exif') it = item('EXIF', 'EXIF', data);
    else if (mark === 0xe1) it = item('XMP', 'XMP', data);
    if (it) items.push(it);
    if (!it?.setup) keep.push(b.subarray(p, p + 2 + n));
    p += 2 + n;
  }
  return { items, clean: () => Buffer.concat([...keep, b.subarray(p)]) };
}

function webp(b) {
  const items = [], keep = [];
  let dropped = 0;
  for (let p = 12; p + 8 <= b.length;) {
    const type = latin(b.subarray(p, p + 4)), n = b.readUInt32LE(p + 4), end = p + 8 + n + (n & 1);
    const known = ['VP8 ', 'VP8L', 'VP8X', 'ALPH', 'ANIM', 'ANMF', 'ICCP'].includes(type);
    const it = !known ? item(type.trim(), type.trim(), b.subarray(p + 8, p + 8 + n)) : null;
    if (it) items.push(it);
    if (it?.setup) dropped |= type === 'EXIF' ? 0x08 : 0x04; else keep.push(Buffer.from(b.subarray(p, end)));
    p = end;
  }
  return { items, clean: () => {
    for (const c of keep) if (latin(c.subarray(0, 4)) === 'VP8X') c[8] &= ~dropped;
    const body = Buffer.concat([Buffer.from('WEBP'), ...keep]), head = Buffer.alloc(8);
    head.write('RIFF'); head.writeUInt32LE(body.length, 4);
    return Buffer.concat([head, body]);
  } };
}

// MP4 and MOV: a box with setup text becomes an empty "free" box of the same size, so nothing else has to move.
function mp4(b) {
  const items = [], hide = [];
  const boxes = (from, to) => {
    const out = [];
    for (let p = from; p + 8 <= to;) {
      let n = b.readUInt32BE(p), h = 8;
      if (n === 1) { n = Number(b.readBigUInt64BE(p + 8)); h = 16; } else if (n === 0) n = to - p;
      if (n < h || p + n > to) break;
      out.push({ type: latin(b.subarray(p + 4, p + 8)), at: p, body: p + h, end: p + n });
      p += n;
    }
    return out;
  };
  const meta = (box) => {
    const start = latin(b.subarray(box.body + 4, box.body + 8)) === 'hdlr' ? box.body : box.body + 4;      // MOV has no version field
    const kids = boxes(start, box.end), keys = [];
    const k = kids.find((x) => x.type === 'keys');
    if (k) for (let p = k.body + 8; p + 8 <= k.end;) { const n = b.readUInt32BE(p); if (n < 8) break; keys.push(b.toString('utf8', p + 8, p + n)); p += n; }
    let found = false;
    for (const list of kids.filter((x) => x.type === 'ilst')) for (const e of boxes(list.body, list.end)) for (const d of boxes(e.body, e.end)) if (d.type === 'data') {
      const nr = b.readUInt32BE(e.at + 4), key = keys[nr - 1] ?? e.type.replace('\u00a9', '');
      const it = item(`${box.type} box`, key.replace(/^.*\./, ''), b.subarray(d.body + 8, d.end));
      items.push(it); found ||= it.setup;
    }
    if (found) hide.push(box);
  };
  const walk = (list) => { for (const x of list) { if (x.type === 'meta') meta(x); else if (['moov', 'udta', 'trak'].includes(x.type)) walk(boxes(x.body, x.end)); } };
  walk(boxes(0, b.length));
  return { items, clean: () => { const c = Buffer.from(b); for (const x of hide) { c.write('free', x.at + 4, 'latin1'); c.fill(0, x.body, x.end); } return c; } };
}

export function inspect(b) {
  if (b.subarray(0, 8).equals(PNG)) return { type: 'PNG', ...png(b) };
  if (b[0] === 0xff && b[1] === 0xd8) return { type: 'JPEG', ...jpeg(b) };
  if (latin(b.subarray(0, 4)) === 'RIFF' && latin(b.subarray(8, 12)) === 'WEBP') return { type: 'WebP', ...webp(b) };
  if (latin(b.subarray(4, 8)) === 'ftyp') return { type: 'MP4/MOV', ...mp4(b) };
  const text = latin(b.subarray(0, 4 << 20)) + latin(b.subarray(Math.max(4 << 20, b.length - (4 << 20))));
  return { type: 'other', items: SETUP.test(text) ? [{ where: 'inside the file', key: 'setup', characters: 0, setup: true, text: '' }] : [], clean: null };
}

export async function checkFile(file, cleanCopy) {
  const b = await readFile(file), r = inspect(b), setup = r.items.filter((i) => i.setup);
  const out = {
    file, type: r.type,
    gives_away: setup.map((i) => ({ what: i.key, characters: i.characters, begins_with: i.text.slice(0, 160) })),
    other_text: r.items.filter((i) => !i.setup).map((i) => i.key),
    ai_label: b.includes('trainedAlgorithmicMedia'),
    content_credentials: b.includes('c2pa'),
    result: setup.length ? 'Anyone who gets this file can read how it was made.' : r.type === 'other' ? 'No known setup text found, this file type is only searched, not taken apart.' : 'No prompt and no setup inside.',
  };
  if (cleanCopy && setup.length) {
    if (!r.clean) out.clean_copy = 'not possible for this file type, export it again without the setup text';
    else {
      const c = r.clean();
      if (inspect(c).items.some((i) => i.setup) || SETUP.test(latin(c))) throw new Error('Could not remove everything, no copy written');
      await writeFile(cleanCopy, c, { flag: 'wx' });     // never overwrites
      out.clean_copy = cleanCopy;
    }
  }
  return out;
}
if (process.argv[2] && import.meta.url === pathToFileURL(process.argv[1]).href) console.log(JSON.stringify(await checkFile(process.argv[2], process.argv[3]), null, 2));
