// Writes a machine-readable "made with AI" label (IPTC DigitalSourceType as XMP) into a PNG or MP4.
// Pixels and video data stay untouched. Node >= 20, no dependencies.
// Usage: node label-ai.mjs <file> [creator tool]
import { pathToFileURL } from 'node:url';
import { readFile, writeFile, rename, appendFile, open } from 'node:fs/promises';
import { extname } from 'node:path';

const SOURCE = 'http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia';
const esc = (s) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
export const xmp = (tool) => Buffer.from(
  `<?xpacket begin="\uFEFF" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">` +
  `<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" ` +
  `xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" ` +
  `Iptc4xmpExt:DigitalSourceType="${SOURCE}" xmp:CreatorTool="${esc(tool)}"/></rdf:RDF></x:xmpmeta><?xpacket end="w"?>`, 'utf8');

const T = new Uint32Array(256).map((_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b) => { let c = 0xffffffff; for (const x of b) c = T[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const SIG = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const MP4_XMP = Buffer.from('be7acfcb97a942e89c71999491e3afac', 'hex');

export async function label(file, tool = 'local image and video studio') {
  const packet = xmp(tool);
  if (extname(file).toLowerCase() === '.png') {
    const b = await readFile(file);
    if (!b.subarray(0, 8).equals(SIG)) throw new Error('Not a PNG file');
    if (b.includes('XML:com.adobe.xmp')) return 'already labelled';
    const body = Buffer.concat([Buffer.from('iTXtXML:com.adobe.xmp\0\0\0\0\0', 'latin1'), packet]);
    const len = Buffer.alloc(4); len.writeUInt32BE(body.length - 4);
    const sum = Buffer.alloc(4); sum.writeUInt32BE(crc(body));
    const at = 8 + 12 + b.readUInt32BE(8);
    await writeFile(`${file}.part`, Buffer.concat([b.subarray(0, at), len, body, sum, b.subarray(at)]));
    await rename(`${file}.part`, file);
    return 'labelled';
  }
  if (extname(file).toLowerCase() === '.mp4') {
    const fh = await open(file, 'r');
    try {
      const { size } = await fh.stat(); const h = Buffer.alloc(24); let pos = 0; let last = 0;
      while (pos + 8 <= size) {
        await fh.read(h, 0, 24, pos);
        let s = h.readUInt32BE(0); last = s;
        if (s === 1) s = Number(h.readBigUInt64BE(8));
        if (h.toString('latin1', 4, 8) === 'uuid' && h.subarray(8, 24).equals(MP4_XMP)) return 'already labelled';
        if (s === 0) throw new Error('Open-ended MP4 box, cannot append');
        if (s < 8) throw new Error('Not a valid MP4 file');
        pos += s;
      }
      if (pos !== size || !last) throw new Error('Not a valid MP4 file');
    } finally { await fh.close(); }
    const head = Buffer.alloc(8); head.writeUInt32BE(8 + 16 + packet.length); head.write('uuid', 4, 'latin1');
    await appendFile(file, Buffer.concat([head, MP4_XMP, packet]));
    return 'labelled';
  }
  throw new Error('Only .png and .mp4 are supported');
}
if (process.argv[2] && import.meta.url === pathToFileURL(process.argv[1]).href) console.log(await label(process.argv[2], process.argv[3]));
