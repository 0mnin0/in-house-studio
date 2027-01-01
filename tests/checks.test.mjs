import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { crc32, deflateSync } from 'node:zlib';
import { countryCode, findLines, judge, modelId } from '../tools/check-licence.mjs';
import { checkFile, inspect } from '../tools/check-file.mjs';
import { label } from '../tools/label-ai.mjs';

// The sentences are written for this test, they are not copied from a real licence.
const model = (text, extra = {}, file = 'LICENSE') => ({ id: 'a/b', readable: true, licence: 'own-licence', gated: false, read: [file], unread: [], hits: findLines(text, file), ...extra });
const cases = [
  ['excluded list', 'Excluded Territories means the European Union, the United Kingdom and South Korea.', 'AT', 'private', 'stop'],
  ['does not apply', 'THIS LICENSE DOES NOT APPLY IN THE EUROPEAN UNION, UNITED KINGDOM AND SOUTH KOREA.', 'DE', 'client_work', 'stop'],
  ['not being granted', 'The rights above are not being granted to anyone located in the E.U. or the United Kingdom.', 'FR', 'client_work', 'stop'],
  ['same line, other country', 'Excluded Territories means the European Union, the United Kingdom and South Korea.', 'BR', 'private', 'read it yourself'],
  ['only non-commercial', 'You may use the model and its weights for non-commercial purposes only.', 'AT', 'client_work', 'stop'],
  ['only non-commercial, private use', 'You may use the model and its weights for non-commercial purposes only.', 'AT', 'private', 'read it yourself'],
  ['law of a country is no limit', 'This agreement is governed by the laws of the United States, without regard to conflict rules.', 'US', 'client_work', 'read it yourself'],
  ['revenue limit', 'If your annual revenue is above 10 million dollars, you need a separate commercial licence.', 'AT', 'client_work', 'read it yourself'],
];
for (const [name, text, country, purpose, want] of cases) test(`licence: ${name}`, () => assert.equal(judge(model(text), country, purpose).result, want));

test('licence: open licence without a limiting line', () => assert.equal(judge(model('Licensed under the Apache License, Version 2.0.', { licence: 'apache-2.0' }), 'AT', 'client_work').result, 'nothing found'));
test('licence: hidden, missing and special cases never look harmless', () => {
  assert.equal(judge(model('', { licence: 'apache-2.0', gated: true }), 'AT', 'client_work').result, 'read it yourself');
  assert.equal(judge(model('', { licence: 'apache-2.0', unread: ['LICENSE'] }), 'AT', 'client_work').result, 'read it yourself');
  assert.equal(judge(model('', { licence: null }), 'AT', 'client_work').result, 'read it yourself');
  assert.equal(judge(model('', { licence: 'cc-by-nc-4.0' }), 'AT', 'client_work').result, 'stop');
  assert.equal(judge(model('', { licence: 'mit-and-apache-2.0' }), 'AT', 'client_work').result, 'nothing found');
  assert.equal(judge(model('', { licence: 'mit-and-own-terms' }), 'AT', 'client_work').result, 'read it yourself');
  assert.equal(judge({ readable: false, why: 'not found or private' }, 'AT', 'client_work').result, 'could not read');
  assert.equal(judge(model('You may use this part for non-commercial purposes only.', { licence: 'apache-2.0' }, 'audio/LICENSE'), 'AT', 'client_work').result, 'read it yourself');
});
test('licence: names, links and countries', () => {
  assert.equal(modelId('https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B/tree/main'), 'Wan-AI/Wan2.2-TI2V-5B');
  assert.throws(() => modelId('just words'));
  for (const x of ['AT', 'at', 'Austria', 'Österreich']) assert.equal(countryCode(x), 'AT');
  assert.equal(countryCode('UK'), 'GB');
  assert.equal(countryCode('Narnia'), undefined);
});

const chunk = (type, data) => { const body = Buffer.concat([Buffer.from(type, 'latin1'), data]), len = Buffer.alloc(4), sum = Buffer.alloc(4); len.writeUInt32BE(data.length); sum.writeUInt32BE(crc32(body)); return Buffer.concat([len, body, sum]); };
const SETUP = '{"3": {"class_type": "KSampler", "inputs": {"seed": 5}}}';
const png = (...texts) => { const h = Buffer.alloc(13); h.writeUInt32BE(1, 0); h.writeUInt32BE(1, 4); h[8] = 8; h[9] = 2; return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', h), ...texts, chunk('IDAT', deflateSync(Buffer.from([0, 9, 9, 9]))), chunk('IEND', Buffer.alloc(0))]); };
const text = (key, value) => chunk('tEXt', Buffer.from(`${key}\0${value}`, 'latin1'));
const box = (type, ...parts) => { const b = Buffer.concat(parts), h = Buffer.alloc(8); h.writeUInt32BE(b.length + 8); h.write(type, 4, 'latin1'); return Buffer.concat([h, b]); };
const mp4 = () => {
  const key = Buffer.from('mdtaprompt'), keyLen = Buffer.alloc(4); keyLen.writeUInt32BE(key.length + 4);
  const one = Buffer.from([0, 0, 0, 1]), zero = Buffer.alloc(4), item = box('data', one, zero, Buffer.from(SETUP)), entry = Buffer.concat([Buffer.alloc(4), one, item]);
  entry.writeUInt32BE(entry.length);
  return Buffer.concat([box('ftyp', Buffer.from('isom\0\0\0\0isom')), box('moov', box('udta', box('meta', zero, box('hdlr', Buffer.alloc(24)), box('keys', zero, one, keyLen, key), box('ilst', entry)))), box('mdat', Buffer.from('picture data'))]);
};

test('file: setup in a PNG is found and removed, picture and other text stay', () => {
  const dirty = png(text('prompt', SETUP), text('Title', 'Cup')), r = inspect(dirty);
  assert.deepEqual(r.items.map((i) => [i.key, i.setup]), [['prompt', true], ['Title', false]]);
  assert.deepEqual(r.clean(), png(text('Title', 'Cup')));
});
test('file: setup in an MP4 is found and removed, nothing moves', () => {
  const dirty = mp4(), r = inspect(dirty), clean = r.clean();
  assert.equal(r.items.filter((i) => i.setup).length, 1);
  assert.equal(clean.length, dirty.length);
  assert.ok(!clean.includes('KSampler') && clean.includes('picture data'));
  assert.equal(inspect(clean).items.length, 0);
});
test('file: writes a copy once and never overwrites', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'studio-')), from = join(dir, 'a.png'), to = join(dir, 'a.clean.png');
  await writeFile(from, png(text('prompt', SETUP)));
  assert.equal((await checkFile(from, to)).clean_copy, to);
  assert.deepEqual(await readFile(to), png());
  await assert.rejects(checkFile(from, to), { code: 'EEXIST' });
  assert.deepEqual(await readFile(from), png(text('prompt', SETUP)));
});
test('file: AI label is written once, reported, and is not mistaken for setup', async () => {
  const file = join(await mkdtemp(join(tmpdir(), 'studio-')), 'a.png');
  await writeFile(file, png());
  assert.equal(await label(file), 'labelled');
  assert.equal(await label(file), 'already labelled');
  const r = await checkFile(file);
  assert.equal(r.ai_label, true);
  assert.equal(r.gives_away.length, 0);
});
