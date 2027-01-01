// Reads the licence of any model on Hugging Face and shows the lines that matter:
// countries, paid work, generated results, and other models it depends on.
// It never says "allowed". It says what it found, where, and what it could not read.
// Node >= 20, no dependencies. Usage: node check-licence.mjs <model or link> [country] [private|own_business|client_work]
import { pathToFileURL } from 'node:url';
const HF = 'https://huggingface.co';
// Accepts "AT", "Austria" or "Österreich".
const COUNTRIES = new Map();
for (const lang of ['en', 'de']) {
  const names = new Intl.DisplayNames([lang], { type: 'region', fallback: 'none' });
  for (let a = 65; a < 91; a++) for (let b = 65; b < 91; b++) {
    const code = String.fromCharCode(a, b), name = names.of(code);
    if (name) COUNTRIES.set(name.toLowerCase(), code);
  }
}
for (const [k, v] of Object.entries({ uk: 'GB', 'great britain': 'GB', england: 'GB', usa: 'US', us: 'US', america: 'US' })) COUNTRIES.set(k, v);
export const countryCode = (x) => (!x ? undefined : COUNTRIES.get(String(x).trim().toLowerCase()) ?? (/^[a-z]{2}$/i.test(String(x).trim()) ? String(x).trim().toUpperCase() : undefined));

const EU = 'AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE'.split(' ');

// Names of regions as licences write them, and the countries they stand for.
const REGIONS = [
  { name: 'the European Union', re: /european union|\bE\.?U\.?\b(?!\w)|european economic area|\bEEA\b/i, has: (c) => EU.includes(c) || ['NO', 'IS', 'LI'].includes(c) },
  { name: 'the United Kingdom', re: /united kingdom|\bU\.?K\.?\b|great britain/i, has: (c) => c === 'GB' },
  { name: 'the United States', re: /united states|\bU\.S\.(?:A\.)?|\bUSA\b/i, has: (c) => c === 'US' },
  { name: 'South Korea', re: /south korea|republic of korea/i, has: (c) => c === 'KR' },
  { name: 'China', re: /(?:people'?s republic of|mainland) china|\bPRC\b/i, has: (c) => c === 'CN' },
];
const LIMITS = /exclud|outside|not (?:be |being )?(?:use|used|licen|available|authori|permit|grant|appl)|does not (?:apply|extend|cover)|prohibit|restrict|except/i;
// Strong enough to say "stop" when the same line names the user's region.
const BLOCKED = /exclud(?:ed|es|ing)|does not apply|(?:not|nor) (?:be |being )?(?:licen[sc]ed|granted|available|authori[sz]ed|permitted|offered|used?\b)|prohibited|other than/i;
const LAW = /governed by|jurisdiction|courts? of|arbitrat|export (?:control|law|admin)|sanction|trade(?:mark)?s? law|copyright law|patent law/i;
const PAID = /non-?commercial|commercial (?:use|purpose|licen|product|activit)|research (?:and evaluation )?(?:only|purposes?)|annual revenue|yearly revenue|million (?:US )?dollars|\$\s?\d+|monthly active users/i;
const RESULTS = /\boutputs?\b|generated content|generated results/i;
const NO_PAID = /non-?commercial (?:use|purpose|research)?.{0,40}only|only for non-?commercial|not (?:be )?(?:use|used).{0,40}commercial|research (?:and evaluation )?(?:purposes )?only|solely for .{0,40}(?:research|non-?commercial)/i;
const OPEN = new Set(['apache-2.0', 'mit', 'bsd-2-clause', 'bsd-3-clause', 'cc0-1.0', 'isc', 'unlicense']);
const NC_LICENCE = /^cc-by-nc/i;                          // standard licences whose terms are well known
const NC_NAME = /non-?commercial|research/i;              // only the name, the text still has to be read

export function modelId(input) {
  const m = String(input).trim().match(/(?:huggingface\.co\/|hf\.co\/)?(?:models\/)?([\w.-]+\/[\w.-]+)/i);
  if (!m) throw new Error('Give a model name like "org/model" or its Hugging Face link');
  return m[1].replace(/[).,]+$/, '');
}

async function get(url, { json = false, max = 400_000 } = {}) {
  for (let i = 0; ; i++) {
    const r = await fetch(url, { headers: { 'user-agent': 'in-house-studio' }, signal: AbortSignal.timeout(20_000) });
    if (r.status === 429 && i < 3) { await new Promise((f) => setTimeout(f, 4000 * (i + 1))); continue; }
    if (!r.ok) return { status: r.status };
    if (json) return { status: 200, data: await r.json() };
    return { status: 200, text: (await r.text()).slice(0, max) };
  }
}

// One entry per line of the file, so a link can jump to it. Long lines are cut around the hit.
export function findLines(text, file) {
  const hits = [];
  text.split(/\r?\n/).forEach((raw, i) => {
    const line = raw.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
    if (line.length < 12) return;
    for (const part of line.length > 600 ? line.split(/(?<=[.;])\s+(?=[A-Z("“])/) : [line]) {
      const regions = REGIONS.filter((r) => r.re.test(part));
      const territory = /excluded territor|applicable territor|\bterritory\b/i.test(part);
      if (regions.length && !LAW.test(part) && (territory || LIMITS.test(part))) hits.push({ kind: 'countries', regions: regions.map((r) => r.name), file, line: i + 1, text: part });
      else if (territory && LIMITS.test(part)) hits.push({ kind: 'countries', regions: [], file, line: i + 1, text: part });
      else if (PAID.test(part)) hits.push({ kind: 'paid work', file, line: i + 1, text: part });
      if (RESULTS.test(part) && LIMITS.test(part) && (territory || /third part|commercial|compete|improve|train/i.test(part))) hits.push({ kind: 'results', file, line: i + 1, text: part });
    }
  });
  return hits;
}
const short = (s, n = 320) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

async function readModel(id) {
  const api = await get(`${HF}/api/models/${id}`, { json: true });
  if (!api.data) return { id, readable: false, why: api.status === 401 || api.status === 404 ? 'not found or private' : `Hugging Face answered ${api.status}` };
  const d = api.data, card = d.cardData ?? {}, sha = d.sha;
  const files = (d.siblings ?? []).map((s) => s.rfilename).filter((f) => !f.includes('/') || /licen[cs]e/i.test(f))
    .filter((f) => f === 'README.md' || /(licen[cs]e|notice|terms|acceptable.?use|use.?policy)[^/]*$/i.test(f)).slice(0, 12);
  const out = { id, sha, readable: true, licence: card.license_name ?? card.license ?? (d.tags ?? []).find((t) => t.startsWith('license:'))?.slice(8) ?? null, gated: Boolean(d.gated), read: [], unread: [], hits: [], uses: new Set() };
  if (Array.isArray(out.licence)) out.licence = out.licence.join(', ');
  for (const f of files) {
    const r = await get(`${HF}/${id}/raw/${sha}/${encodeURI(f)}`);
    if (!r.text) { out.unread.push(f); continue; }
    out.read.push(f);
    out.hits.push(...findLines(r.text, f).map((h) => ({ ...h, link: `${HF}/${id}/blob/${sha}/${f}#L${h.line}` })));
    if (f === 'README.md') for (const m of r.text.matchAll(/(?<![\w.-])(?:www\.)?huggingface\.co\/(?!datasets|spaces|papers|collections|docs|blog)([\w.-]+\/[\w.-]+)/g)) {
      const around = r.text.slice(Math.max(0, m.index - 220), m.index + 260);
      if (/download|load|requires?|first use|\bvae\b|encoder|decoder|checkpoint|component|weights/i.test(around)) out.uses.add(m[1].replace(/[).,]+$/, ''));
    }
  }
  for (const b of [card.base_model ?? []].flat()) if (/^[\w.-]+\/[\w.-]+$/.test(b)) out.uses.add(b);
  out.uses.delete(id);
  const link = card.license_link;
  if (link && !/^licen[cs]e/i.test(link) && !files.some((f) => link.endsWith(f))) out.unread.push(link);
  return out;
}

// What the found lines mean for one country and one purpose. The strictest finding wins.
export function judge(m, country, purpose) {
  if (!m.readable) return { result: 'could not read', reason: m.why };
  const paid = purpose !== 'private', whole = (h) => !h.file.includes('/');     // licences in subfolders only cover that folder
  const mine = (h) => h.kind === 'countries' && REGIONS.some((r) => h.regions.includes(r.name) && r.has(country));
  const region = country && m.hits.find((h) => mine(h) && whole(h) && BLOCKED.test(h.text));
  if (region) return { result: 'stop', reason: 'a line about countries leaves yours out', hit: region };
  const noPaid = paid && m.hits.find((h) => whole(h) && NO_PAID.test(h.text));
  if (noPaid) return { result: 'stop', reason: 'not for paid work', hit: noPaid };
  if (paid && NC_LICENCE.test(m.licence ?? '')) return { result: 'stop', reason: `${m.licence} is not for paid work` };
  const part = m.hits.find((h) => !whole(h) && ((mine(h) && BLOCKED.test(h.text)) || (paid && NO_PAID.test(h.text))));
  if (part) return { result: 'read it yourself', reason: `the licence in "${part.file}" limits a part of it`, hit: part };
  if (m.unread.length || m.gated) return { result: 'read it yourself', reason: `${m.gated ? 'access form, the licence text stays hidden without it' : `could not read: ${m.unread.join(', ')}`}${NC_NAME.test(m.licence ?? '') ? `, and it is called "${m.licence}"` : ''}` };
  if (!m.licence) return { result: 'read it yourself', reason: 'no licence given' };
  const line = m.hits.find((h) => h.kind === 'countries');
  if (line) return { result: 'read it yourself', reason: 'has a line about countries', hit: line };
  if (!String(m.licence).toLowerCase().split(/\s*(?:,|\+|-and-|\sand\s)\s*/).every((x) => OPEN.has(x))) return { result: 'read it yourself', reason: `has its own licence: ${m.licence}` };
  return { result: 'nothing found', reason: `${m.licence}, no limiting line in ${m.read.length} file${m.read.length === 1 ? '' : 's'}` };
}

const ORDER = ['stop', 'could not read', 'read it yourself', 'nothing found'];
export async function checkLicence(input, { country: where, purpose = 'client_work', depth = 6 } = {}) {
  const country = countryCode(where);
  if (where && !country) throw new Error(`Unknown country: ${where}`);
  const id = modelId(input), main = await readModel(id);
  const parts = [];
  if (main.readable) for (const p of [...main.uses].slice(0, depth)) parts.push(await readModel(p));
  const rows = [main, ...parts].map((m, i) => ({ model: m.id, part: i ? 'mentioned as a part or base' : 'the model itself', licence: m.licence ?? 'none given', ...judge(m, country, purpose) }));
  const worst = rows.reduce((a, b) => (ORDER.indexOf(b.result) < ORDER.indexOf(a.result) ? b : a));
  return {
    model: id, country: country ?? 'not given', purpose, result: worst.result, because_of: worst.model,
    rows: rows.map(({ hit, ...r }) => ({ ...r, ...(hit ? { line: short(hit.text), link: hit.link } : {}) })),
    more_lines: (main.hits ?? []).slice(0, 12).map((h) => ({ about: h.kind, line: short(h.text), link: h.link })),
    not_checked: main.uses?.size > depth ? [...main.uses].slice(depth) : [],
    read_on: new Date().toISOString().slice(0, 10),
    note: 'Finds lines, does not replace reading them. "Nothing found" is not a permission. Not legal advice.',
  };
}
if (process.argv[2] && import.meta.url === pathToFileURL(process.argv[1]).href) console.log(JSON.stringify(await checkLicence(process.argv[2], { country: process.argv[3], purpose: process.argv[4] }), null, 2));
