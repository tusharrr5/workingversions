/** Everything the pages show, read from the test results at build time. */
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { clash, compare, minor, minors, pythonLines, SYSTEMS, type Asks, type Needs, type Python, type Verdict } from './match.ts';

const root = join(process.cwd(), '..');
function read<T>(path: string, fallback: T): T {
  const file = join(root, path);
  return existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : fallback;
}

export interface Cause { package: string; last_good: string; first_bad: string; released: string; error: string }
export interface Step { action: string; result: string; pins?: string[] }
export interface Cell {
  verdict: Verdict; raw: string; tested: string; lock?: string; fixed_lock?: string; reason?: string; why?: string;
  step?: string; error?: string; fix?: string[]; causes?: Cause[]; trace?: Step[]; run?: string;
  ranks?: { rules?: number[]; model?: number[] };
}
export interface Pair { a: string; b: string; probe: string; with: string[]; checked: string; cells: Record<string, Cell>; slug: string; name: string }
export interface Problem {
  slug: string; signature: string; type: string; message: string; final: string; packages: string[]; traceback: string;
  step: string; first_seen: string; fixes: { fix: string[]; causes: Cause[] }[];
}
interface Library { title: string; about: string }
interface Listed { version: string; released: string; share: number }

export const brand = read('src/compatlab/brand.json', { name: '', command: '', origin: '', base: '', repo: '', analytics: '', google: '', indexnow: '' });
const catalog = read('src/compatlab/catalog.json', { libraries: {} as Record<string, Library>, pairs: [] as Pair[], recipes: {} as Record<string, { title: string; packages: string[]; probe: string }> });
export const libraries = catalog.libraries;
export const versions = read('data/versions.json', { libraries: {} as Record<string, { downloads: number; versions: Listed[] }> }).libraries;

export const pairs: Pair[] = catalog.pairs
  .map(({ a, b }) => ({ ...read(`data/pairs/${a}--${b}.json`, { cells: {} } as Pair), slug: `${a}-${b}`, name: `${a}--${b}` }))
  .filter((pair) => Object.keys(pair.cells).length > 0);
/** What each release of a library asks for from the other library of the pair. */
export const needsOf = (name: string) => read(`data/needs/${name}.json`, {} as Needs);
/** The same for a table: newest first, with releases that ask for the same thing in one row. */
export function asks(name: string, library: string, third?: string) {
  const rows: { from: string; to: string; rule: string }[] = [];
  const needs = third ? needsOf(name).through![third] : needsOf(name);
  for (const [version, rule] of Object.entries(needs[library] ?? {})) {
    if (rows[0]?.rule === rule) rows[0].to = version;
    else rows.unshift({ from: version, to: version, rule });
  }
  return rows.some((row) => row.rule) ? rows : [];
}
/** The packages that often keep the two libraries of a pair apart, because each wants its own version of them. */
export function between({ name, a, b }: Pair) {
  const rules = (third: string, library: string) => Object.values(needsOf(name).through![third][library]);
  return Object.keys(needsOf(name).through ?? {}).filter((third) => {
    const [ours, theirs] = [rules(third, a), rules(third, b)];
    const clashes = ours.reduce((sum, x) => sum + theirs.filter((y) => clash(x, y)).length, 0);
    return clashes > 0.2 * ours.length * theirs.length;
  });
}
/** Every final release of a library, oldest first, with the Python versions per system that it has files for. */
export const pythonsOf = (library: string) => read(`data/pythons/${library}.json`, { releases: {} as Record<string, Python> }).releases;
/** What every tested release asks for, without the packages that only one library wants. */
const wants = read('data/asks.json', {} as Asks);
const askers = new Map<string, Set<string>>();
for (const [library, releases] of Object.entries(wants)) for (const name of Object.values(releases).flatMap(Object.keys)) askers.set(name, (askers.get(name) ?? new Set()).add(library));
export const asksOf: Asks = Object.fromEntries(Object.entries(wants).map(([library, releases]) => [library, Object.fromEntries(Object.entries(releases).map(([version, rules]) => [version, Object.fromEntries(Object.entries(rules).filter(([name]) => name in libraries || askers.get(name)!.size > 1))]))]));
/** Which Python versions can install the newest release of a library, with everything that it needs. */
export const newest = read('data/newest.json', {} as Record<string, { version: string; linux: string; windows: string; mac: string }>);
/** Which releases each Python can install. Systems with the same answers share a column. */
export function byPython(library: string) {
  const releases = Object.entries(pythonsOf(library)).filter(([, python]) => Object.keys(python).length);
  const all = [...new Set(releases.flatMap(([, python]) => Object.values(python).flatMap(minors)))].sort((x, y) => y - x);
  const cell = (system: string, wanted: number) => {
    const runs: string[][] = [];
    let open = false;
    for (const [version, python] of releases) {
      const fits = minors(python[system]).includes(wanted);
      if (fits && open) runs[runs.length - 1].push(version);
      else if (fits) runs.push([version]);
      open = fits;
    }
    const newest = releases[releases.length - 1][0];
    return runs.map((run) => (run[run.length - 1] === newest ? (run.length > 1 ? `${run[0]} or newer` : newest) : run.length > 1 ? `${run[0]} to ${run[run.length - 1]}` : run[0])).join(', ');
  };
  const columns = new Map<string, { names: string[]; cells: string[] }>();
  for (const system of Object.keys(SYSTEMS)) {
    const cells = all.map((wanted) => cell(system, wanted));
    const same = columns.get(cells.join('|'));
    if (same) same.names.push(SYSTEMS[system]); else columns.set(cells.join('|'), { names: [SYSTEMS[system]], cells });
  }
  const found = [...columns.values()];
  return { columns: found.map(({ names }) => (names.length < 2 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`)), rows: all.map((wanted, i) => ({ python: `3.${wanted}`, cells: found.map(({ cells }) => cells[i]) })) };
}
/** Releases with the same files in one row, newest first. */
export function pythonRows(library: string) {
  const rows: { from: string; to: string; lines: string[] }[] = [];
  for (const [version, python] of Object.entries(pythonsOf(library))) {
    const lines = new Set(Object.values(python)).size === 1 && Object.keys(python).length === Object.keys(SYSTEMS).length ? [pythonLines(python)[0].split(':')[0]] : pythonLines(python);
    if (rows[0]?.lines.join() === lines.join()) rows[0].to = version; else rows.unshift({ from: version, to: version, lines });
  }
  return rows;
}
export const locksOf = (name: string) => read(`data/locks/${name}.json`, { locks: {} as Record<string, string[]> }).locks;

const book = read('data/errors.json', { errors: {} as Record<string, Omit<Problem, 'slug'>> }).errors;
export const problems: Problem[] = Object.entries(book).map(([slug, entry]) => ({ slug, ...entry }));
export const problem = (slug?: string) => problems.find((p) => p.slug === slug);

const tried = read('data/recipes.json', { recipes: {} as Record<string, { history: Cell[] }> }).recipes;
const recipeLocks = locksOf('recipes');
export const recipes = Object.entries(catalog.recipes)
  .filter(([slug]) => tried[slug])
  .map(([slug, recipe]) => {
    const history = tried[slug].history;
    const good = history.find((run) => run.raw === 'works' || run.raw === 'fixable');
    const lock = good ? recipeLocks[good.fixed_lock ?? good.lock ?? ''] ?? [] : [];
    const main = recipe.packages.map((name) => lock.find((pin) => pin.startsWith(`${name}==`)) ?? name).map(publicPin);
    return { slug, ...recipe, history, good, lock: lock.map(publicPin), main };
  });

export function publicPin(pin: string) { return pin.replace(/\+.*$/, ''); }
// Part of every data address, so that a page never reads results that a browser kept from an older build.
export const build = Date.now().toString(36);
export const link = (path = '/') => `${brand.base}${path}`;
export const absolute = (path = '/') => `${brand.origin}${brand.base}${path}`;
export const title = (name: string) => libraries[name]?.title ?? name;
export const source = `https://github.com/${brand.repo}`;
export const number = (n: number) => n.toLocaleString('en-US');
export function day(date: string) {
  return new Date(`${date}T00:00:00Z`).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
}

export const count = (cells: Cell[], verdict: Verdict) => cells.filter((cell) => cell.verdict === verdict).length;
export const allCells = pairs.flatMap((pair) => Object.values(pair.cells));
export const latestDay = allCells.reduce((last, cell) => (cell.tested > last ? cell.tested : last), '');
export const good = (cell?: Cell) => cell?.verdict === 'works' || cell?.verdict === 'fixable';

/** What a test does, read from the test itself so the page cannot drift from the code. */
const tests = readFileSync(join(root, 'src/compatlab/probes.py'), 'utf8').split(/^def /m);
export const stepsOf = (probe: string) => [...(tests.find((part) => part.startsWith(`${probe}(`)) ?? '').matchAll(/step\("([^"]+)"\)/g)].map((found) => found[1]);

/** The versions of both libraries that this pair has results for, newest first. */
export function axes(pair: Pair) {
  const keys = Object.keys(pair.cells).map((key) => key.split('|'));
  const sorted = (i: number) => [...new Set(keys.map((key) => key[i]))].sort((x, y) => compare(y, x));
  return { rows: sorted(0), columns: sorted(1) };
}

/** When a set does not work: the closest version of either library that does, with the other one kept. */
export function near(pair: Pair, a: string, b: string): Record<string, string> {
  const { rows, columns } = axes(pair);
  const closest = (all: string[], from: string, ok: (version: string) => boolean) => {
    const distance = (version: string) => Math.abs(all.indexOf(version) - all.indexOf(from));
    return all.filter(ok).sort((x, y) => distance(x) - distance(y))[0];
  };
  const works = (x: string, y: string) => pair.cells[`${x}|${y}`]?.verdict === 'works';
  const found = { [pair.a]: closest(rows, a, (v) => works(v, b)), [pair.b]: closest(columns, b, (v) => works(a, v)) };
  return Object.fromEntries(Object.entries(found).filter(([, version]) => version));
}

/** "2.5 to 2.16", or "2.5, 2.7 to 2.9" when something in between does not work. */
export function ranges(all: string[], ok: (version: string) => boolean) {
  const runs: string[][] = [];
  let open = false;
  for (const version of [...all].sort(compare)) {
    if (ok(version)) { if (open) runs[runs.length - 1].push(version); else runs.push([version]); }
    open = ok(version);
  }
  return runs.map((run) => (run.length > 1 ? `${minor(run[0])} to ${minor(run[run.length - 1])}` : minor(run[0]))).join(', ');
}

/** Every release that broke at least one set we tested, newest first. */
export const breakages = (() => {
  const found = new Map<string, { package: string; version: string; released: string; last_good: string; sets: number; errors: Set<string>; pairs: Set<string> }>();
  for (const pair of pairs) for (const cell of Object.values(pair.cells)) for (const cause of cell.causes ?? []) {
    const key = `${cause.package} ${cause.first_bad}`;
    const entry = found.get(key) ?? { package: cause.package, version: cause.first_bad, released: cause.released, last_good: cause.last_good, sets: 0, errors: new Set(), pairs: new Set() };
    entry.sets += 1;
    entry.errors.add(cause.error); // what this release does itself, which can differ from the error of the whole set
    entry.pairs.add(pair.slug);
    found.set(key, entry);
  }
  return [...found.values()].sort((x, y) => y.released.localeCompare(x.released) || y.sets - x.sets);
})();

/** Where an error showed up. */
export function sightings(slug: string) {
  return pairs.flatMap((pair) => Object.entries(pair.cells).filter(([, cell]) => cell.error === slug && cell.verdict !== 'unknown')
    .map(([key, cell]) => ({ pair, a: key.split('|')[0], b: key.split('|')[1], cell })));
}
export const seen = problems.map((p) => ({ ...p, sets: sightings(p.slug) })).filter((p) => p.sets.length || recipes.some((r) => r.history.some((h) => h.error === p.slug)))
  .sort((x, y) => y.sets.length - x.sets.length);
/** Some messages start with an empty line. */
export const firstLine = (p: Problem) => p.message.split('\n').find((line) => line.trim())?.trim() ?? '';
export const headline = (p: Problem) => `${p.type}: ${firstLine(p)}`.replace(/\s*\([^()\s]*\.(?:py|so)\)/g, '').replace(/:\s*$/, '');

/** The releases that gave exactly this error when we ran them. */
export const started = (p: Problem) => [...new Set(p.fixes.flatMap((f) => f.causes).filter((c) => c.error === p.signature).map((c) => `${c.package} ${c.first_bad}`))];
/** An error as a release gave it, with its own page if there is one. */
export function said(signature: string) {
  const known = seen.find((p) => p.signature === signature);
  return { text: known ? headline(known) : signature.replace(/<version>/g, 'x'), page: known && link(`/errors/${known.slug}/`) };
}
