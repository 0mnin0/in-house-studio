#!/usr/bin/env node
// The two checks from the command line. No graphics card, no Claude, no installation, Node >= 20.
//   npx github:0mnin0/in-house-studio licence <model or link> --country Austria --for client_work
//   npx github:0mnin0/in-house-studio file <picture or video> [--clean]
// Add --json for the full result. Exit code: 0 nothing found, 1 error, 2 stop or setup inside, 3 read it yourself.
import { parseArgs } from 'node:util';
import { parse, join } from 'node:path';
import { checkLicence } from './check-licence.mjs';
import { checkFile } from './check-file.mjs';

const HELP = `In-house Studio

  licence <model or link> [--country Austria] [--for private|own_business|client_work]
      Reads the licence of a model on Hugging Face and of the parts it mentions.
      Shows the lines about countries, paid work and results, with links.

  file <picture or video> [--clean]
      Shows whether the prompt or the whole setup is still inside a finished file.
      --clean writes a copy without it. Picture and sound stay the same.

  --json   full result for scripts`;

const wrap = (text, indent, width = 96) => {
  const out = []; let line = '';
  for (const w of text.split(' ')) { if (line && (line + ' ' + w).length > width) { out.push(line); line = w; } else line = line ? `${line} ${w}` : w; }
  return [...out, line].map((l) => indent + l).join('\n');
};

async function licence(model, o) {
  const purpose = o.for ?? 'client_work';
  if (!['private', 'own_business', 'client_work'].includes(purpose)) throw new Error('--for must be private, own_business or client_work');
  const r = await checkLicence(model, { country: o.country, purpose });
  if (o.json) console.log(JSON.stringify(r, null, 2));
  else {
    console.log(`\n${r.model}\n${r.result.toUpperCase()}${r.because_of !== r.model ? `  because of ${r.because_of}` : ''}\nCountry: ${r.country} · Purpose: ${purpose.replace('_', ' ')} · Read on ${r.read_on}\n`);
    for (const x of r.rows) {
      console.log(`  ${x.result.padEnd(17)} ${x.model}  (${x.licence})\n${wrap(x.reason, '                    ')}`);
      if (x.line) console.log(`${wrap(`"${x.line}"`, '                    ')}\n                    ${x.link}`);
    }
    if (r.country === 'not given') console.log('\n  Add --country to check the lines about countries against yours.');
    if (r.not_checked.length) console.log(`\n  Not checked: ${r.not_checked.join(', ')}`);
    console.log(`\n${r.note}\n`);
  }
  return { stop: 2, 'nothing found': 0 }[r.result] ?? 3;
}

async function file(path, o) {
  const { dir, name, ext } = parse(path);
  const r = await checkFile(path, o.clean ? join(dir, `${name}.clean${ext}`) : undefined);
  if (o.json) console.log(JSON.stringify(r, null, 2));
  else {
    console.log(`\n${path} (${r.type})\n${r.result}\n`);
    for (const x of r.gives_away) console.log(`  ${x.what}, ${x.characters} characters\n${wrap(`"${x.begins_with}"`, '    ')}`);
    console.log(`  AI label: ${r.ai_label ? 'yes' : 'no'} · Content credentials: ${r.content_credentials ? 'yes' : 'no'}`);
    console.log(r.clean_copy ? `  Clean copy: ${r.clean_copy}\n` : r.gives_away.length ? '  Add --clean for a copy without it.\n' : '');
  }
  return r.gives_away.length ? 2 : 0;
}

try {
  const { values, positionals: [what, target] } = parseArgs({ allowPositionals: true, options: { country: { type: 'string' }, for: { type: 'string' }, clean: { type: 'boolean' }, json: { type: 'boolean' }, help: { type: 'boolean' } } });
  if (values.help || !target || !['licence', 'license', 'file'].includes(what)) { console.log(HELP); process.exitCode = values.help ? 0 : 1; }
  else process.exitCode = await (what === 'file' ? file : licence)(target, values);
} catch (e) { console.error(e.code === 'ENOENT' ? `File not found: ${process.argv[3]}` : e.code === 'EEXIST' ? 'The clean copy already exists, nothing was changed' : e.message); process.exitCode = 1; }
