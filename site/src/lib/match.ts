/** Understand what someone pasted and find the matching test results. No page code in here, so it is easy to test. */

export type Verdict = 'works' | 'fixable' | 'breaks' | 'conflict' | 'unknown';
export interface Pin { name: string; version: string }
export interface Result { verdict: Verdict; fix?: string[]; error?: string; reason?: string; step?: string; tested: string; near?: Record<string, string>; /** Versions that the packages allow, but that nobody ran together. */ fits?: Record<string, string>; causes?: { package: string; first_bad: string; released: string; started?: boolean }[] }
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

// What a package asks for, as error messages write it. It is not a version that somebody has.
const ASKS = /(?:requires|depends[ \t\r\n]+on|has requirement)[ \t\r\n]+[A-Za-z0-9._-]+(?:\[[A-Za-z0-9,._-]*\])?(?:[ \t]?[<>=!~]{1,3}[ \t]?[0-9][0-9A-Za-z.*+_-]*,?)+/g;

/** Versions from a requirements file, `pip freeze`, `pip list` or a plain sentence. */
export function readVersions(pasted: string, known: string[]): Pin[] {
  const text = pasted.replace(ASKS, ' ');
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
  return known.filter((name) => !pins.some((pin) => pin.name === name) && entry(text, name));
}
/** The place where a list names a library, with the rule behind the name. */
// [^\S\n] is a space within one line: with \s, a text with thousands of empty lines would freeze the page.
const entry = (text: string, name: string) => new RegExp(`(?:^[^\\S\\n]*(?:-[^\\S\\n]*)?|["'])${spelled(name)}(?:\\[[^\\]]*\\])?[^\\S\\n]*(?:([<>~^!=][^\\n;"'@]*)|[@;,"']|$)`, 'im').exec(text.replace(/(^|\s)#.*/g, '$1'));
/** What a list asks for from a library without an exact version, such as ">=2.0,<3". */
export const ruleOf = (text: string, name: string) => (entry(text, name)?.[1] ?? '').replace(/\s|,\s*$/g, '')
  .replace(/~=((?:\d+\.)*)(\d+)\.(\d+)(?=,|$)/g, (_, start, last, end) => `>=${start}${last}.${end},<${start}${Number(last) + 1}`);
/** A pip command, or a question in one line such as "torch for transformers 4.44.2": every library gets a line. */
export function perLine(text: string, known: string[]): string {
  const all = [...known, ...Object.keys(NICKNAMES)].sort((x, y) => y.length - x.length);
  const spread = (line: string) => {
    const found: string[] = [];
    let rest = line;
    for (const name of all) rest = rest.replace(new RegExp(`(?<![\\w.-])${spelled(name)}(?![\\w-])(?:\\[[^\\]]*\\])?(${RULE})?`, 'gi'), (_, rule = '') => { found.push(normal(name) + rule); return ' '; });
    return found.length ? found.join('\n') : line;
  };
  const lines = text.trim().split('\n');
  return lines.map((line) => (line.length < 300 && (lines.length === 1 || /\bpip3? install\s/.test(line)) ? spread(line) : line)).join('\n');
}

const [SIGN, NUMBER] = ['(?:==|>=|<=|!=|~=|<|>)', '[0-9][0-9A-Za-z+*]*(?:\\.[0-9A-Za-z*][0-9A-Za-z+*]*)*'];
const RULE = `${SIGN} ?${NUMBER}(?:, ?${SIGN} ?${NUMBER})*`;
const NAME = '([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?:\\[[A-Za-z0-9,._ -]*\\])?';
// What pip and uv print when no file of a package fits the Python or the computer.
const NOT_FOUND = [
  `(?:No matching distribution found for|that satisfies the requirement) ["'\`]?${NAME}(${RULE})?`,
  `(?<![A-Za-z0-9._-])${NAME}(${RULE}) has no (?:usable )?wheels`,
  `there is no version of ${NAME}(${RULE})?`,
  `(?<![A-Za-z0-9._-])${NAME}(${RULE}) depends on Python`,
  `Package ["']${NAME}()["'] requires a different Python`,
];
export interface NotFound { name: string; rule: string; listed: string[] | null }

/** Packages that an installer could not find, what was asked for, and the versions that pip could see. */
export function notFound(text: string): NotFound[] {
  const flat = text.replace(/[ \t\r\n]+/g, ' ');
  const found = new Map<string, [string, string]>();
  for (const pattern of NOT_FOUND) for (const [, name, rule] of flat.matchAll(new RegExp(pattern, 'g'))) {
    const plain = name.toLowerCase().replace(/[-_.]+/g, '-');
    if (!found.has(plain)) found.set(plain, [name.replace(/[.-]/g, '\\$&'), rule ?? '']);
  }
  return [...found].map(([plain, [name, rule]]) => {
    // uv names every release that it tried, and after that what somebody asked for.
    const wanted = new RegExp(`you require ${name}(${RULE})?(?![A-Za-z0-9._\\[-])`).exec(flat);
    const listed = new RegExp(`that satisfies the requirement ${name}(?:${RULE})? \\(from versions: ([^)]*)\\)`).exec(flat);
    return { name: plain, rule: (wanted ? wanted[1] ?? '' : rule).replaceAll(' ', ''), listed: listed && listed[1].split(', ').filter((version) => version !== 'none') };
  });
}

export const SYSTEMS: Record<string, string> = { linux: 'Linux', 'linux-arm': 'Linux on ARM', windows: 'Windows', mac: 'Macs with an Apple chip', 'mac-intel': 'Macs with an Intel chip' };
/** The Python versions per system that a release has files for, such as { linux: '3.8-3.10 3.12' }. */
export type Python = Record<string, string>;

/** The numbers in "3.8-3.10 3.12": 8, 9, 10 and 12. */
export const minors = (spans = '') => spans.split(' ').filter(Boolean).flatMap((span) => {
  const ends = span.split('-').map((end) => Number(end.slice(2)));
  return Array.from({ length: ends[ends.length - 1] - ends[0] + 1 }, (_, i) => ends[0] + i);
});
export const inWords = (spans: string) => spans.replaceAll('-', ' to ').replaceAll(/(?<=\d) (?=\d)/g, ' and ');

/** The systems that a release has files for, with one line per range of Python versions. */
export const pythonLines = (python: Python) => [...new Set(Object.values(python))].map((spans) => {
  const systems = Object.keys(SYSTEMS).filter((system) => python[system] === spans).map((system) => SYSTEMS[system]);
  return `Python ${inWords(spans)}: ${systems.length < 2 ? systems[0] : `${systems.slice(0, -1).join(', ')} and ${systems[systems.length - 1]}`}`;
});

export interface PythonHelp { version: string; python: Python; near: string[]; last: Record<string, string[]>; use: string; yours: string; fits: string[] }
/** Why an installer finds no file: what PyPI has for this release, and which Python the error text shows. */
export function pythonHelp(releases: Record<string, Python>, rule: string, listed: string[] | null): PythonHelp {
  const exact = new RegExp(`^==${NUMBER}$`).test(rule) && !rule.includes('*') ? rule.slice(2) : '';
  const made = Object.keys(releases).filter((version) => Object.keys(releases[version]).length); // oldest first
  let version = Object.keys(releases).find((one) => exact && compare(one, exact) === 0) ?? '';
  // These are final releases only, so nobody can say from them that a pre-release does not exist.
  if (!version && !/^[0-9.]+$/.test(exact.split('+')[0])) version = (rule ? made.filter((one) => allows(one, rule)) : []).at(-1) ?? made.at(-1) ?? '';
  const python = releases[version] ?? {};
  const answer: PythonHelp = { version, python, near: [], last: {}, use: '', yours: '', fits: [] };
  if (Object.keys(python).length) {
    for (const system of Object.keys(SYSTEMS)) {
      const has = made.filter((one) => system in releases[one]).at(-1);
      if (!(system in python) && has) answer.last[system] = [has, releases[has][system]];
    }
    const every = Object.values(python).map(minors);
    const shared = every[0].filter((minor) => every.every((one) => one.includes(minor)));
    // The Python of our own tests if it fits, or else the closest one.
    answer.use = `3.${(shared.length ? shared : every[0]).sort((x, y) => Math.abs(x - 12) - Math.abs(y - 12) || x - y)[0]}`;
  } else {
    const [older, newer] = [made.filter((one) => compare(one, exact) < 0), made.filter((one) => compare(one, exact) > 0)];
    answer.near = [...older.slice(-1), ...newer.slice(0, 1)];
  }
  const seen = (listed ?? []).filter((one) => Object.keys(releases[one] ?? {}).length);
  if (seen.length) {
    answer.fits = [seen[0], seen[seen.length - 1]];
    const past = made.filter((one) => compare(one, seen[seen.length - 1]) <= 0);
    // Every Python sees its own list of releases, so the list in the error text shows which Python it was.
    const all = new Set(made.flatMap((one) => Object.values(releases[one]).flatMap(minors)));
    const same = [...all].filter((minor) => Object.keys(SYSTEMS).some((system) => past.filter((one) => minors(releases[one][system]).includes(minor)).join() === seen.join()));
    answer.yours = same.length === 1 ? `3.${same[0]}` : '';
  }
  return answer;
}

/** PyTorch keeps builds such as 2.4.1+cu121 on its own server and not on PyPI. */
export function ownIndex(library: string, rule: string): string {
  const build = /\+(cpu|xpu|cu[0-9]+|rocm[0-9.]+)$/.exec(rule);
  return build && ['torch', 'torchvision', 'torchaudio'].includes(library) ? `https://download.pytorch.org/whl/${build[1]}` : '';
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
type Rules = Record<string, Record<string, string>>;
/** What each release asks for from the other library of the pair, and in "through" from packages that both use. Empty text for nothing. */
export type Needs = Rules & { through?: Record<string, Rules> };
export type Tested = Pick<Result, 'verdict' | 'fix'>;

const known = new Map<string, boolean>();
/** Whether no version fits all of these rules, such as >=1,<2 and >=2. */
export function clash(...rules: string[]): boolean {
  const both = rules.join(',');
  if (!known.has(both)) {
    const starts = ['0', ...[...both.matchAll(/(?:>=|==|>)([0-9.]+)/g)].map((limit) => limit[1])];
    // If any version fits, then one of the lower limits does, or the first version after it.
    known.set(both, starts.every((start) => ['.0.0', '.0.0.0.1'].every((end) => allows(start + end, both) === false)));
  }
  return known.get(both)!;
}

/** The packages whose own rules forbid this set, and the reason. */
function forbids(needs: Needs, versions: Asked): { owners: string[]; reason: string } {
  const [a, b] = Object.keys(versions);
  const rule = (name: string) => needs[name]?.[versions[name]];
  const owners = [[a, b], [b, a]].filter(([name, other]) => rule(name) && allows(versions[other], rule(name)) === false).map(([name]) => name);
  if (owners.length) return { owners, reason: `${owners[0]} ${versions[owners[0]]} needs ${owners[0] === a ? b : a}${rule(owners[0])}.` };
  for (const [third, wanted] of Object.entries<Rules>(needs.through ?? {})) {
    const [x, y] = [a, b].map((name) => wanted[name]?.[versions[name]]);
    if (x && y && clash(x, y)) return { owners: [a, b], reason: `${a} ${versions[a]} needs ${third}${x} but ${b} ${versions[b]} needs ${third}${y}.` };
  }
  return { owners: [], reason: '' };
}

/** The closest version of the other library that passed our test with one of these. */
function swap(cells: Record<string, Tested>, asked: Asked, owners: string[]): Asked {
  for (const owner of owners) {
    const place = Object.keys(asked).indexOf(owner);
    const other = Object.keys(asked)[1 - place];
    const works = Object.keys(cells).filter((key) => cells[key].verdict === 'works').map((key) => key.split('|')).filter((key) => key[place] === asked[owner]).map((key) => key[1 - place]).sort(compare);
    if (works.length) return { [other]: works.find((version) => compare(version, asked[other]) > 0) ?? works[works.length - 1] };
  }
  return {};
}

/** The newest version of the other library that the packages themselves allow with each of these. */
function allowed(needs: Needs, asked: Asked, owners: string[]): Asked {
  const found: Asked = {};
  for (const other of owners.flatMap((owner) => Object.keys(asked).filter((name) => name !== owner))) {
    const newest = Object.keys(needs[other] ?? {}).sort(compare).reverse().find((version) => !forbids(needs, { ...asked, [other]: version }).owners.length);
    if (newest) found[other] = newest;
  }
  return found;
}

/** The tested set that answers for two versions, the package rule that forbids them, or what is around them. */
export function lookUp(cells: Record<string, Tested>, asked: Asked, needs: Needs): { key?: string; refused?: Pick<Result, 'verdict' | 'reason' | 'near' | 'fits'>; around?: Around } {
  const [a, b] = Object.keys(asked);
  const plain = Object.fromEntries(Object.entries(asked).map(([name, version]) => [name, version.split('+')[0]]));
  const exact = `${plain[a]}|${plain[b]}`;
  const { owners, reason } = forbids(needs, plain);
  if (owners.length && !(exact in cells)) {
    const near = swap(cells, plain, owners);
    const fits = Object.keys(near).length ? {} : allowed(needs, plain, owners);
    return { refused: { verdict: 'conflict', reason, near, ...(Object.keys(fits).length > 0 && { fits }) } };
  }
  // A test that stopped at the rule of one release says nothing about another release whose own rule we know.
  const beside = new Set(Object.keys(cells).filter((key) => {
    if (cells[key].verdict !== 'conflict' || key === exact) return false;
    const [x, y] = key.split('|');
    const { owners: stopped } = forbids(needs, { [a]: x, [b]: y });
    return stopped.length > 0 && stopped.every((owner) => plain[owner] in (needs[owner] ?? {}));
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

/** What every tested release asks for: library, version, package, rule. */
export type Asks = Record<string, Record<string, Record<string, string>>>;
/** Why the packages themselves keep two releases apart, also for libraries that we never test together. */
export function apart(asks: Asks, versions: Asked): string {
  const plain = Object.fromEntries(Object.entries(versions).map(([name, version]) => [name, version.split('+')[0]]));
  const [a, b] = Object.keys(plain);
  const [mine, theirs] = [a, b].map((name) => asks[name]?.[plain[name]] ?? {});
  const through = Object.fromEntries(Object.keys(mine).sort().filter((third) => theirs[third]).map((third) => [third, { [a]: { [plain[a]]: mine[third] }, [b]: { [plain[b]]: theirs[third] } }]));
  return forbids({ [a]: { [plain[a]]: mine[b] }, [b]: { [plain[b]]: theirs[a] }, through } as Needs, plain).reason;
}

type Pair = { a: string; b: string; cells: Record<string, Tested>; needs: Needs };
/** The extra pins that the pairs of this set need, such as numpy<2. */
export const extras = (set: Record<string, string>, pairs: Pair[]) => [...new Set(pairs.filter(({ a, b }) => a in set && b in set).flatMap(({ a, b, cells }) => cells[`${set[a]}|${set[b]}`]?.fix ?? []))];
/**
 * Versions for a whole list, as new as possible, where every pair that we test has passed. A rule is what the list
 * asks for, and an empty one fits everything. "pinned" also takes sets that pass with extra pins, and "close" those
 * where we ran the same minor release.
 */
export function choose(rules: Record<string, string>, tested: Record<string, string[]>, pairs: Pair[], asks: Asks = {}, how: 'passed' | 'pinned' | 'close' = 'passed'): Record<string, string> | undefined {
  const names = Object.keys(rules);
  const set: Record<string, string> = {};
  let steps = 0;
  const passes = (name: string) => pairs.filter(({ a, b }) => (a === name || b === name) && a in set && b in set).every(({ a, b, cells, needs }) => {
    const key = how === 'close' ? lookUp(cells, { [a]: set[a], [b]: set[b] }, needs).key : `${set[a]}|${set[b]}`;
    return key !== undefined && (cells[key]?.verdict === 'works' || (how === 'pinned' && cells[key]?.verdict === 'fixable' && Boolean(cells[key].fix?.length)));
  }) && Object.keys(set).every((other) => other === name || !apart(asks, { [name]: set[name], [other]: set[other] }));
  const place = (i: number): boolean => {
    if (i === names.length) return extras(set, pairs).every((pin) => {
      const [, name, rule] = /^([\w.-]+)(.*)$/.exec(pin)!;
      const wanted = Object.entries(set).map(([library, version]) => asks[library]?.[version]?.[name]);
      return (!(name in set) || allows(set[name], rule) === true) && !wanted.some((other) => other && clash(other, rule));
    });
    for (const version of [...tested[names[i]]].sort((x, y) => compare(y, x))) {
      if (rules[names[i]] && !allows(version, rules[names[i]])) continue;
      if (++steps > 4000) return false;
      set[names[i]] = version;
      if (passes(names[i]) && place(i + 1)) return true;
      delete set[names[i]];
    }
    return false;
  };
  return place(0) ? set : undefined;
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
/** Every two libraries of a list that we never test together. */
export function othersIn(pins: Pin[], index: Index): Asked[] {
  const have = Object.keys(index.libraries).flatMap((name) => pins.filter((pin) => pin.name === name).slice(0, 1));
  return have.flatMap((x, i) => have.slice(i + 1).filter((y) => !index.pairs.some(({ a, b }) => (a === x.name && b === y.name) || (a === y.name && b === x.name))).map((y) => ({ [x.name]: x.version, [y.name]: y.version })));
}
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
