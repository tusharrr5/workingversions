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

/** Whether a version fits a rule such as >=2.26,<3. Undefined if nobody can be sure, as for 2.26 with >=2.26.1. */
export function allows(version: string, rule: string): boolean | undefined {
  const plain = version.split('+')[0];
  const limits = rule.split(',').map((part) => /^(>=|<=|==|!=|<|>)(\d+(?:\.\d+)*)$/.exec(part));
  if (!/^\d+(?:\.\d+)*$/.test(plain) || !limits.every(Boolean)) return undefined;
  const ends = [plain, plain.split('.').length > 2 ? plain : `${plain}.99999`];
  const fits = limits.flatMap((part) => (part![1] === '==' ? ['>=', '<='] : [part![1]]).map((sign) => ends.map((end) => {
    const way = Math.sign(compare(end, part![2]));
    return { '>=': way >= 0, '<=': way <= 0, '<': way < 0, '>': way > 0, '!=': way !== 0 }[sign]!;
  })));
  return fits.every((fit) => fit.every(Boolean)) ? true : fits.every((fit) => fit.some(Boolean)) ? undefined : false;
}

export type Asked = Record<string, string>;
/** What each release of a library asks for from the other library of the pair. Empty text for nothing. */
export type Needs = Record<string, Record<string, string>>;
export type Tested = Pick<Result, 'verdict' | 'fix'>;

/** Whether this release itself asks for another version of the other library. */
function refuses(needs: Needs, owner: string, version: string, other: string): boolean {
  const rule = needs[owner]?.[version];
  return Boolean(rule) && allows(other, rule) === false;
}

/** The tested set that answers for two versions, the package rule that forbids them, or what is around them. */
export function lookUp(cells: Record<string, Tested>, asked: Asked, needs: Needs): { key?: string; refused?: Pick<Result, 'verdict' | 'reason' | 'near'>; around?: Around } {
  const [a, b] = Object.keys(asked);
  const plain = Object.fromEntries(Object.entries(asked).map(([name, version]) => [name, version.split('+')[0]]));
  const exact = `${plain[a]}|${plain[b]}`;
  for (const [owner, other] of [[a, b], [b, a]]) {
    if (exact in cells || !refuses(needs, owner, plain[owner], plain[other])) continue;
    const place = owner === a ? 0 : 1;
    const works = Object.keys(cells).filter((key) => cells[key].verdict === 'works').map((key) => key.split('|')).filter((key) => key[place] === plain[owner]).map((key) => key[1 - place]).sort(compare);
    const closestOne = works.find((version) => compare(version, plain[other]) > 0) ?? works.at(-1);
    return { refused: { verdict: 'conflict', reason: `${owner} ${plain[owner]} needs ${other}${needs[owner][plain[owner]]}.`, near: closestOne ? { [other]: closestOne } : {} } };
  }
  // A test that stopped at the rule of one release says nothing about another release whose own rule we know.
  const beside = new Set(Object.keys(cells).filter((key) => {
    if (cells[key].verdict !== 'conflict' || key === exact) return false;
    const [x, y] = key.split('|');
    const stopped = [refuses(needs, a, x, y) && a, refuses(needs, b, y, x) && b].filter((owner) => owner !== false);
    return stopped.length > 0 && stopped.every((owner) => plain[owner] in needs[owner]);
  }));
  const key = find(Object.fromEntries(Object.entries(cells).filter(([key]) => !beside.has(key))), asked[a], asked[b]);
  return key ? { key } : { around: around(cells, asked, beside) };
}

export interface Around { verdict: Verdict; fix: string[]; from: string[]; to: string[] }
/** What the tested sets on all sides of an untested one say. Nothing if a version is newer or older than ours. */
export function around(cells: Record<string, Tested>, asked: Asked, beside = new Set<string>()): Around | undefined {
  let sides: string[][] = [];
  let used: string[][] = [];
  for (const wide of [false, true]) { // look past the same minor release only if it has nothing to say
    sides = Object.values(asked).map((version, place) => {
      const often = new Map<string, number>();
      for (const key of Object.keys(cells)) often.set(key.split('|')[place], (often.get(key.split('|')[place]) ?? 0) + 1);
      // A version that somebody asked for once has too few results to say anything about its neighbours.
      const tested = testedVersions(cells, place).filter((v) => often.get(v)! * 2 >= Math.max(...often.values()));
      const [same] = closest(version, tested).slice(0, 1).filter((v) => !wide || v === version.split('+')[0]);
      const here = /^\d*(?:\.\d+)*/.exec(version)![0];
      const [newer, older] = [tested.filter((v) => compare(v, here) > 0), tested.filter((v) => compare(v, here) < 0)];
      return same ? [same] : newer.length && older.length ? [older[0], newer[newer.length - 1]] : [];
    });
    const corners = sides[0].flatMap((x) => sides[1].map((y) => [x, y]));
    if (!corners.every((corner) => corner.join('|') in cells)) return undefined;
    used = corners.filter((corner) => !beside.has(corner.join('|')));
    if (used.length) break;
  }
  if (!used.length) return undefined;
  const sets = used.map((corner) => cells[corner.join('|')]);
  const fixes = [...new Set(sets.map((set) => (set.fix ?? []).join(' ')))];
  const ends = sides.map((side, place) => side.filter((version) => used.some((corner) => corner[place] === version)));
  const answer: Around = { from: ends.map((end) => end[0]), to: ends.map((end) => end[end.length - 1]), verdict: 'unknown', fix: [] };
  if (sets.every((set) => set.verdict === 'works')) answer.verdict = 'works';
  else if (sets.every((set) => set.verdict === 'breaks' || set.verdict === 'conflict')) answer.verdict = 'breaks';
  else if (sets.every((set) => set.verdict === 'fixable') && fixes.length === 1 && fixes[0]) Object.assign(answer, { verdict: 'fixable', fix: sets[0].fix });
  return answer;
}

/** How often lookUp() is right without a test: hide every tested version once and compare with the real result. */
export function measure(pairs: { a: string; b: string; cells: Record<string, Tested>; needs: Needs }[]) {
  const score = { rule: { right: 0, all: 0 }, works: { right: 0, all: 0 }, fixable: { right: 0, all: 0 }, breaks: { right: 0, all: 0 } };
  const count = (kind: keyof typeof score, right: boolean) => { score[kind].all += 1; score[kind].right += Number(right); };
  for (const { a, b, cells, needs } of pairs) for (const [key, cell] of Object.entries(cells)) {
    if (cell.verdict === 'unknown') continue;
    const [x, y] = key.split('|');
    const asked = { [a]: x, [b]: y };
    if (lookUp({}, asked, needs).refused) { count('rule', cell.verdict === 'conflict'); continue; }
    for (const place of [0, 1]) {
      const others = Object.fromEntries(Object.entries(cells).filter(([other]) => other.split('|')[place] !== [x, y][place]));
      if (closest([x, y][place], testedVersions(others, place)).length) continue;
      const { around: guess } = lookUp(others, asked, needs);
      if (!guess || guess.verdict === 'unknown' || guess.verdict === 'conflict') continue;
      const really = cell.verdict === 'conflict' ? 'breaks' : cell.verdict;
      count(guess.verdict, really === guess.verdict && (really !== 'fixable' || guess.fix.join() === cell.fix?.join()));
    }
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
