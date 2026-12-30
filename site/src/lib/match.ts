/** Understand what someone pasted and find the matching test results. No page code in here, so it is easy to test. */

export type Verdict = 'works' | 'fixable' | 'breaks' | 'conflict' | 'unknown';
export interface Pin { name: string; version: string }
export interface Result { verdict: Verdict; fix?: string[]; error?: string; reason?: string; step?: string; tested: string; near?: Record<string, string>; causes?: { package: string; first_bad: string; released: string; started?: boolean }[] }
export interface Index { libraries: Record<string, string[]>; pairs: { a: string; b: string }[] }
export interface KnownError { slug: string; message: string; fix: string[]; started_with?: string[] }

const NICKNAMES: Record<string, string> = { pytorch: 'torch', sklearn: 'scikit-learn', chroma: 'chromadb', faiss: 'faiss-cpu', 'hugging-face-hub': 'huggingface-hub' };

export const normal = (name: string) => {
  const plain = name.toLowerCase().replace(/[-_.\s]+/g, '-');
  return NICKNAMES[plain] ?? plain;
};
const parts = (version: string) => version.replace(/^v/, '').split('+')[0].split(/[.-]/).map((part) => (/^\d+$/.test(part) ? Number(part) : part));

export function compare(a: string, b: string): number {
  const [x, y] = [parts(a), parts(b)];
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const [p, q] = [x[i] ?? 0, y[i] ?? 0];
    if (p === q) continue;
    if (typeof p === 'number' && typeof q === 'number') return p - q;
    return typeof p === 'number' ? (p ? 1 : -1) : typeof q === 'number' ? (q ? -1 : 1) : p < q ? -1 : 1;
  }
  return 0;
}
export const minor = (version: string) => version.split('+')[0].split('.').slice(0, 2).join('.');

const spelled = (name: string) => name.split('-').join('[-_.\\s]?');

/** Versions from a requirements file, `pip freeze`, `pip list` or a plain sentence. */
export function readVersions(text: string, known: string[]): Pin[] {
  const found = new Map<string, string>();
  for (const [, name, version] of text.matchAll(/^name = "([\w.-]+)"\r?\nversion = "([^"]+)"/gm)) found.set(normal(name), version);
  for (const [, name, version] of text.matchAll(/^[^\S\n]*["']?([A-Za-z][\w.-]*)(?:\[[^\]]*\])?\s*===?\s*v?(\d\w*(?:[.+]\w+)*)/gm)) found.set(normal(name), version);
  for (const name of [...known, ...Object.keys(NICKNAMES)]) {
    const near = new RegExp(`(?<![\\w.-])${spelled(name)}(?:\\[[^\\]]*\\])?(?:\\s*={1,3}\\s*(?:["']|\\{version = ")?|\\s*[@:]\\s*|\\s+(?:version\\s+)?)v?(\\d+(?:\\.\\w+)*)`, 'i').exec(text);
    if (near && !found.has(normal(name))) found.set(normal(name), near[1]);
  }
  return [...found].map(([name, version]) => ({ name, version }));
}

/** Libraries that a list names without an exact version, so nobody can say which one gets installed. */
export function looseNames(text: string, known: string[], pins: Pin[]): string[] {
  if (text.includes('[[package]]')) return []; // a lock file: everything has an exact version
  const lines = text.replace(/(^|\s)#.*/g, '$1');
  // [^\S\n] is a space within one line: with \s, a text with thousands of empty lines would freeze the page.
  const entry = (name: string) => new RegExp(`(?:^[^\\S\\n]*(?:-[^\\S\\n]*)?|["'])${spelled(name)}(?:\\[[^\\]]*\\])?[^\\S\\n]*(?:[<>~^!=@;,"']|$)`, 'im');
  return known.filter((name) => !pins.some((pin) => pin.name === name) && entry(name).test(lines));
}

/** The tested versions that can answer for this one: first the same, then others from its minor release. */
export function closest(version: string, tested: string[]): string[] {
  const same = tested.filter((t) => compare(t, version) === 0);
  const near = tested.filter((t) => minor(t) === minor(version));
  const wide = tested.filter((t) => /^\d+$/.test(version) && t.split('.')[0] === version).sort((x, y) => compare(y, x));
  return [...new Set([...same, ...near, ...wide])];
}

/** Every version in the results of a pair, newest first. Place 0 is the first library and 1 the second. */
const testedVersions = (cells: Record<string, unknown>, place: number) => [...new Set(Object.keys(cells).map((key) => key.split('|')[place]))].sort((x, y) => compare(y, x));

/** The tested set that answers for these two versions. */
export function find(cells: Record<string, unknown>, a: string, b: string): string | undefined {
  const [ours, theirs] = [closest(a, testedVersions(cells, 0)), closest(b, testedVersions(cells, 1))];
  return ours.flatMap((x) => theirs.map((y) => `${x}|${y}`)).find((key) => key in cells);
}

export interface Around { verdict: Verdict; fix: string[]; from: string[]; to: string[] }
/** What the tested sets on all sides of an untested one say. Nothing if a version is newer or older than ours. */
export function around(cells: Record<string, Pick<Result, 'verdict' | 'fix'>>, a: string, b: string): Around | undefined {
  const sides = [a, b].map((version, place) => {
    const often = new Map<string, number>();
    for (const key of Object.keys(cells)) often.set(key.split('|')[place], (often.get(key.split('|')[place]) ?? 0) + 1);
    // A version that somebody asked for once has too few results to say anything about its neighbours.
    const tested = testedVersions(cells, place).filter((v) => often.get(v)! * 2 >= Math.max(...often.values()));
    const [same] = closest(version, tested);
    const here = /^\d*(?:\.\d+)*/.exec(version)![0];
    const [newer, older] = [tested.filter((v) => compare(v, here) > 0), tested.filter((v) => compare(v, here) < 0)];
    return same ? [same] : newer.length && older.length ? [older[0], newer[newer.length - 1]] : [];
  });
  const sets = sides[0].flatMap((x) => sides[1].map((y) => cells[`${x}|${y}`]));
  if (!sets.length || !sets.every(Boolean)) return undefined;
  const fixes = [...new Set(sets.map((set) => (set.fix ?? []).join(' ')))];
  const answer: Around = { from: sides.map((side) => side[0]), to: sides.map((side) => side[side.length - 1]), verdict: 'unknown', fix: [] };
  if (sets.every((set) => set.verdict === 'works')) answer.verdict = 'works';
  else if (sets.every((set) => set.verdict === 'breaks' || set.verdict === 'conflict')) answer.verdict = 'breaks';
  else if (sets.every((set) => set.verdict === 'fixable') && fixes.length === 1 && fixes[0]) Object.assign(answer, { verdict: 'fixable', fix: sets[0].fix });
  return answer;
}

/** How often around() is right: hide every tested version once and compare its guess with the real result. */
export function measure(grids: Record<string, Pick<Result, 'verdict' | 'fix'>>[]) {
  const score = { works: { right: 0, all: 0 }, fixable: { right: 0, all: 0 }, breaks: { right: 0, all: 0 } };
  for (const cells of grids) for (const [key, cell] of Object.entries(cells)) for (const place of [0, 1]) {
    const asked = key.split('|');
    const others = Object.fromEntries(Object.entries(cells).filter(([other]) => other.split('|')[place] !== asked[place]));
    if (cell.verdict === 'unknown' || closest(asked[place], testedVersions(others, place)).length) continue;
    const guess = around(others, asked[0], asked[1]);
    if (!guess || guess.verdict === 'unknown' || guess.verdict === 'conflict') continue;
    const really = cell.verdict === 'conflict' ? 'breaks' : cell.verdict;
    score[guess.verdict].all += 1;
    if (really === guess.verdict && (really !== 'fixable' || guess.fix.join() === cell.fix?.join())) score[guess.verdict].right += 1;
  }
  return score;
}

export function satisfies(version: string, rule: string): boolean {
  const [, , sign, limit] = /^([\w.-]+?)(==|<)(.+)$/.exec(rule) ?? [];
  if (!sign) return false;
  return sign === '<' ? compare(version, limit) < 0 : compare(version, limit) === 0;
}

/** The pairs we test that are both in the list, with the versions it gives. */
export function pairsIn(pins: Pin[], index: Index) {
  const has = new Map(pins.map((pin) => [pin.name, pin.version]));
  return index.pairs.filter(({ a, b }) => has.has(a) && has.has(b)).map(({ a, b }) => ({ a, b, asked: [has.get(a)!, has.get(b)!] as [string, string] }));
}

/** A set that needs a pin is fine when the pasted versions already include that pin. */
export function settle(result: Result, pins: Pin[]): Result {
  if (result.verdict !== 'fixable' || !result.fix?.length) return result;
  const has = new Map(pins.map((pin) => [pin.name, pin.version]));
  const done = result.fix.every((rule) => {
    const [, name = '', sign] = /^([\w.-]+?)(?:(==|<).+)?$/.exec(rule) ?? [];
    const version = has.get(normal(name));
    return Boolean(version) && (!sign || satisfies(version!, rule));
  });
  return done ? { ...result, verdict: 'works', fix: [] } : result;
}

const bare = (text: string) => text.toLowerCase().replace(/(?:\/[^\s'"():,]+)+/g, ' ').replace(/\d+(?:\.\w+)+/g, '#').replace(/[^a-z0-9_#]+/g, ' ').trim();

/** What to do in words: "pin a<2", or "add six" for a package that was missing. */
export function remedy(fix: string[]) {
  const pins = fix.filter((line) => /[<=]/.test(line));
  const added = fix.filter((line) => !pins.includes(line));
  const parts = [['add', added], ['pin', pins]].filter(([, lines]) => lines.length).map(([verb, lines]) => `${verb} ${(lines as string[]).join(' and ')}`);
  return parts.join(' and ') || 'change one of the two versions';
}

/** Known errors that appear in the pasted text, best match first. */
export function findErrors(text: string, errors: KnownError[]): { error: KnownError; exact: boolean }[] {
  const pasted = ` ${bare(text)} `;
  const words = new Set(pasted.split(' '));
  return errors
    .map((error) => {
      const said = error.message.split(': ').slice(1).join(': '); // what it says, without the type of the error in front
      const [full, line] = [bare(error.message), bare(said)];
      const wanted = [...new Set(line.split(' '))];
      const enough = wanted.length >= 4;
      const exact = line !== '' && (pasted.includes(` ${full} `) || (enough && pasted.includes(` ${line} `)));
      // Names in quotes tell similar errors apart, so a close match must have all of them.
      const named = bare([...said.matchAll(/['"`]([^'"`]+)['"`]/g)].map((found) => found[1]).join(' ')).split(' ').filter(Boolean);
      const share = enough && named.every((word) => words.has(word)) ? wanted.filter((word) => words.has(word)).length / wanted.length : 0;
      return { error, exact, score: exact ? 1 + line.length / 1000 : share };
    })
    .filter(({ score }) => score >= 0.8)
    .sort((x, y) => y.score - x.score)
    .slice(0, 3)
    .map(({ error, exact }) => ({ error, exact }));
}
