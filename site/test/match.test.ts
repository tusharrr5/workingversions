// The same cases as tests/test_check.py, so the website and the command line always agree.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { allows, apart, around, choose, clash, closest, extras, find, findErrors, inWords, lookUp, looseNames, measure, notFound, othersIn, ownIndex, pairsIn, perLine, pythonHelp, pythonLines, readVersions, remedy, ruleOf, settle } from '../src/lib/match.ts';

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
test('offers the newest set that passed for a list without versions', () => {
  const known = ['transformers', 'torch', 'accelerate', 'peft', 'numpy', 'torchvision', 'scikit-learn'];
  const [works, breaks] = [{ verdict: 'works' as const }, { verdict: 'breaks' as const }];
  const tested = { transformers: ['4.9.0', '5.0.0', '4.10.0'], torch: ['2.4.1', '2.9.0', '2.10.0'], numpy: ['1.26.4', '2.0.0'] };
  const pairs = [
    { a: 'transformers', b: 'torch', needs: {}, cells: { '4.9.0|2.4.1': works, '4.10.0|2.4.1': works, '4.10.0|2.10.0': works, '5.0.0|2.10.0': breaks, '5.0.0|2.9.0': works } },
    { a: 'torch', b: 'numpy', needs: {}, cells: { '2.4.1|1.26.4': works, '2.9.0|1.26.4': breaks, '2.10.0|2.0.0': works } },
  ];
  const asks: [Record<string, string>, string][] = [
    [{ transformers: '', torch: '' }, '5.0.0 2.9.0'], [{ transformers: '<5', torch: '' }, '4.10.0 2.10.0'], [{ transformers: '==4.9.0', torch: '' }, '4.9.0 2.4.1'], [{ torch: '==2.4.1', transformers: '' }, '2.4.1 4.10.0'],
    [{ transformers: '', torch: '<2' }, ''], [{ transformers: '^4.9', torch: '' }, ''], [{ transformers: '', torch: '', numpy: '' }, '4.10.0 2.10.0 2.0.0'], [{ numpy: '<2', transformers: '', torch: '' }, '1.26.4 4.10.0 2.4.1'],
    [{ transformers: '==5.0.0', torch: '', numpy: '' }, ''],
  ];
  for (const [rules, expected] of asks) assert.equal(Object.values(choose(rules, tested, pairs) ?? {}).join(' '), expected, JSON.stringify(rules));
  // Nobody tests transformers with numpy, but the packages say which releases can meet.
  const rules = { transformers: { '4.10.0': { numpy: '<2', other: '>=1,<2' }, '4.9.0': { other: '>=1,<2' } }, numpy: { '2.0.0': { other: '>=3' }, '1.26.4': {} } };
  assert.deepEqual(choose({ transformers: '', torch: '', numpy: '' }, tested, pairs, rules), { transformers: '4.10.0', torch: '2.4.1', numpy: '1.26.4' });
  for (const [versions, reason] of cases.apart.sets) assert.equal(apart(cases.apart.asks, versions), reason, JSON.stringify(versions));
  const index = { libraries: { torch: [], numpy: [], peft: [], timm: [] }, pairs: [{ a: 'torch', b: 'numpy' }, { a: 'timm', b: 'torch' }] };
  assert.deepEqual(othersIn(pins({ peft: '1', timm: '2', torch: '3', flask: '4' }), index), [{ torch: '3', peft: '1' }, { peft: '1', timm: '2' }]);
  // Nobody ran numpy 2.0.0 with torch 2.4.1, but a test of the same minor release may count.
  const more = [{ a: 'torch', b: 'numpy', needs: {}, cells: { '2.4.0|2.0.0': works } }];
  assert.deepEqual((['passed', 'pinned', 'close'] as const).map((how) => choose({ torch: '==2.4.1', numpy: '' }, tested, more, {}, how)), [undefined, undefined, { torch: '2.4.1', numpy: '2.0.0' }]);
  // A set may need an extra pin. When the list has that library too, its version has to fit the pin.
  const held = [{ ...pairs[0], cells: { '5.0.0|2.4.1': { verdict: 'fixable' as const, fix: ['numpy<2'] }, '4.10.0|2.4.1': { verdict: 'fixable' as const, fix: [] } } }];
  const pinned = choose({ transformers: '', torch: '' }, tested, held, {}, 'pinned')!;
  assert.deepEqual([choose({ transformers: '', torch: '' }, tested, held), pinned, extras(pinned, held)], [undefined, { transformers: '5.0.0', torch: '2.4.1' }, ['numpy<2']]);
  assert.deepEqual(choose({ transformers: '', torch: '', numpy: '' }, tested, held, {}, 'pinned'), { transformers: '5.0.0', torch: '2.4.1', numpy: '1.26.4' });
  assert.equal(choose({ transformers: '', torch: '' }, tested, held, { torch: { '2.4.1': { numpy: '>=2' } } }, 'pinned'), undefined);
  const list = 'torchvision>=0.1\ntransformers[torch] >= 4.40, < 5  # why\n- torch>=2.0,\n"accelerate"\npeft = "^0.10"';
  assert.deepEqual(['transformers', 'torch', 'accelerate', 'peft', 'numpy'].map((name) => ruleOf(list, name)), ['>=4.40,<5', '>=2.0', '', '=', '']);
  const short = ['torch~=2.4', 'torch ~= 2.4.1', 'torch~=2.4.1,!=2.4.3', 'torch~=2'].map((text) => ruleOf(text, 'torch'));
  assert.deepEqual(short, ['>=2.4,<3', '>=2.4.1,<2.5', '>=2.4.1,<2.5,!=2.4.3', '~=2']);
  const texts: [string, string[]][] = [
    ['pip install -U transformers torch', ['torch', 'transformers']], ['x = 1\n!uv pip install "transformers>=4" torch\n!pip install peft', ['peft', 'torch', 'transformers']], ['Transformers, torch and Accelerate', ['accelerate', 'torch', 'transformers']],
    ['PyTorch + sklearn', ['scikit-learn', 'torch']], ['which torch works with transformers 4.44.2?', ['torch']], ['transformers==4.44.2 torch', ['torch']], ['torch-geometric and torchvision', ['torchvision']],
    ['hello there', []], ['transformers 4.44.2, torch 2.4.1', []], ['I love torch\nand numpy very much', []],
  ];
  for (const [text, expected] of texts) assert.deepEqual(looseNames(perLine(text, known), known, readVersions(text, known)).sort(), expected, text);
  assert.deepEqual(['transformers', 'torch'].map((name) => ruleOf(perLine('pip install "transformers>=4.40,<5" torch', known), name)), ['>=4.40,<5', '']);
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
