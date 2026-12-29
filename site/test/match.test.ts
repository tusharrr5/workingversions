// The same cases as tests/test_check.py, so the website and the command line always agree.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { closest, findErrors, plan, readVersions, remedy, settle } from '../src/lib/match.ts';

const cases = JSON.parse(readFileSync(new URL('../../tests/cases.json', import.meta.url), 'utf8'));
const pins = (map: Record<string, string>) => Object.entries(map).map(([name, version]) => ({ name, version }));

test('reads versions', () => {
  for (const [text, expected] of cases.versions) assert.deepEqual(Object.fromEntries(readVersions(text, Object.keys(cases.index.libraries)).map((p) => [p.name, p.version.split('+')[0]])), expected, text);
});
test('finds the closest tested version', () => {
  for (const [version, tested, expected] of cases.closest) assert.equal(closest(version, tested) ?? null, expected, version);
});
test('sees a pin that is already there', () => {
  for (const [fix, has, verdict] of cases.settle) assert.equal(settle({ verdict: 'fixable', fix, tested: '' }, pins(has)).verdict, verdict, JSON.stringify([fix, has]));
});
test('says what to do', () => {
  for (const [fix, expected] of cases.remedy) assert.equal(remedy(fix as string[]), expected);
});
test('matches errors', () => {
  for (const [text, expected] of cases.errors) assert.deepEqual(findErrors(text, cases.known).map((m) => [m.error.slug, m.exact]), expected, text);
});
test('separates tested pairs from the rest', () => {
  const found = plan(pins({ transformers: '4.44.2', torch: '2.4.0', 'huggingface-hub': '9.9', openai: '1.40.0' }), cases.index);
  assert.deepEqual(found.known.map((k) => k.key), ['4.44.2|2.4.1']);
  assert.deepEqual(found.missing.map((m) => m.asked), [['4.44.2', '9.9']]);
});
