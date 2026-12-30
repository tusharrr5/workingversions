// The same cases as tests/test_check.py, so the website and the command line always agree.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { allows, around, clash, closest, find, findErrors, inWords, lookUp, looseNames, measure, notFound, ownIndex, pairsIn, pythonHelp, pythonLines, readVersions, remedy, settle } from '../src/lib/match.ts';

const cases = JSON.parse(readFileSync(new URL('../../tests/cases.json', import.meta.url), 'utf8'));
const pins = (map: Record<string, string>) => Object.entries(map).map(([name, version]) => ({ name, version }));

test('reads versions', () => {
  for (const [text, expected] of cases.versions) assert.deepEqual(Object.fromEntries(readVersions(text, Object.keys(cases.index.libraries)).map((p) => [p.name, p.version.split('+')[0]])), expected, text);
});
test('finds the closest tested version', () => {
  for (const [version, tested, expected] of cases.closest) assert.deepEqual(closest(version, tested), expected, version);
});
test('finds the set that answers', () => {
  for (const [cells, a, b, expected] of cases.find) assert.equal(find(Object.fromEntries(cells.map((key: string) => [key, {}])), a, b) ?? null, expected, `${a} ${b}`);
});
test('knows what the neighbours of an untested set say', () => {
  for (const [about, cells, a, b, expected] of cases.around) assert.deepEqual(around(cells, { x: a, y: b }) ?? null, expected, about);
});
test('reads what an installer could not find', () => {
  for (const [text, expected] of cases.not_found) assert.deepEqual(notFound(text), expected, text);
});
test('explains which Python fits', () => {
  for (const [about, releases, rule, listed, expected] of cases.python_help) assert.deepEqual(pythonHelp(releases, rule, listed), expected, about);
  for (const [python, expected] of cases.python_lines) assert.deepEqual(pythonLines(python), expected);
  for (const [spans, expected] of cases.spans) assert.equal(inWords(spans), expected);
  for (const [library, rule, expected] of cases.own_index) assert.equal(ownIndex(library, rule), expected);
});
test('reads the rules of a package', () => {
  for (const [version, rule, expected] of cases.allows) assert.equal(allows(version, rule) ?? null, expected, `${version} ${rule}`);
});
test('looks up two versions', () => {
  // JSON leaves out what is undefined, so turn it into null first.
  const plain = (value: object) => Object.fromEntries(Object.entries(value).map(([name, one]) => [name, one ?? null]));
  for (const [rules, expected] of cases.clash) assert.equal(clash(...(rules as string[])), expected, rules.join(' and '));
  for (const [about, cells, needs, asked, expected] of cases.lookup) assert.deepEqual(plain(lookUp(cells, asked, needs)), expected, about);
});
test('measures its own guesses', () => {
  const [works, breaks] = [{ verdict: 'works' as const }, { verdict: 'conflict' as const }];
  // Hiding 2.0 is a right guess. Hiding 3.0 is a wrong one, because both of its neighbours work.
  const names = { a: 'x', b: 'y', needs: {} };
  const score = measure([{ ...names, cells: { '1.0|1.0': works, '2.0|1.0': works, '3.0|1.0': breaks, '4.0|1.0': works } }, { ...names, cells: { '1.0|1.0': works, '2.0|1.0': works, '3.0|1.0': works } }]);
  assert.deepEqual(score, { rule: { right: 0, all: 0 }, works: { right: 1, all: 2 }, fixable: { right: 0, all: 0 }, breaks: { right: 0, all: 0 } });
  // Hide y 1.0.0 or y 3.0.0: what x 1.0.0 asks for still gives the right answer.
  const refused = { '1.0.0|1.0.0': breaks, '1.0.0|2.0.0': works, '1.0.0|3.0.0': breaks };
  assert.deepEqual(measure([{ ...names, needs: { x: { '1.0.0': '==2.0.0' } }, cells: refused }]).rule, { right: 2, all: 2 });
});
test('names what has no exact version', () => {
  const known = Object.keys(cases.index.libraries);
  for (const [text, expected] of cases.loose) assert.deepEqual(looseNames(text, known, readVersions(text, known)).sort(), [...expected].sort(), text);
});
test('sees a pin that is already there', () => {
  for (const [fix, has, verdict] of cases.settle) assert.equal(settle({ verdict: 'fixable', fix, tested: '' }, pins(has)).verdict, verdict, JSON.stringify([fix, has]));
});
test('reads a long empty text quickly', () => {
  const text = `${'\n'.repeat(50_000)}torch==2.4.1\ntransformers>=4\n${' '.repeat(50_000)}`;
  const known = Object.keys(cases.index.libraries);
  const started = performance.now();
  const found = readVersions(text, known);
  assert.deepEqual([found, looseNames(text, known, found)], [pins({ torch: '2.4.1' }), ['transformers']]);
  assert.ok(performance.now() - started < 5000);
});
test('says what to do', () => {
  for (const [fix, expected] of cases.remedy) assert.equal(remedy(fix as string[]), expected);
});
test('matches errors', () => {
  for (const [text, expected] of cases.errors) assert.deepEqual(findErrors(text, cases.known).map((m) => [m.error.slug, m.exact]), expected, text);
});
test('looks at the pairs that are both in the list', () => {
  const found = pairsIn(pins({ transformers: '4.44.2', torch: '2.4.0', 'huggingface-hub': '9.9', openai: '1.40.0' }), cases.index);
  assert.deepEqual(found.map((pair) => pair.asked), [['4.44.2', '9.9'], ['4.44.2', '2.4.0']]);
});
