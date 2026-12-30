/** The free JSON API: plain files, so it is fast and never goes down on its own. */
import { asksOf, axes, brand, breakages, good, headline, latestDay, libraries, locksOf, near, needsOf, newest, pairs, problem, publicPin, pythonsOf, recipes, seen, started } from '../../../lib/data.ts';
import { compare } from '../../../lib/match.ts';

const about = { updated: latestDay, python: '3.12', platform: 'linux-x86_64, CPU build of PyTorch', license: 'CC-BY-4.0', source: `https://github.com/${brand.repo}` };

function versionsByLibrary() {
  const all: Record<string, Set<string>> = {};
  for (const pair of pairs) {
    const { rows, columns } = axes(pair);
    for (const [name, list] of [[pair.a, rows], [pair.b, columns]] as const) for (const version of list) (all[name] ??= new Set()).add(version);
  }
  return Object.fromEntries(Object.entries(all).map(([name, set]) => [name, [...set].sort((x, y) => compare(y, x))]));
}

export function getStaticPaths() {
  const files: Record<string, unknown> = {
    index: { ...about, libraries: versionsByLibrary(), pairs: pairs.map(({ a, b }) => ({ a, b })) },
    errors: {
      ...about,
      errors: seen.map((p) => ({ slug: p.slug, message: headline(p), fix: p.fixes[0]?.fix ?? [], started_with: started(p), causes: p.fixes[0]?.causes ?? [], sets: p.sets.length })),
    },
    recipes: { ...about, recipes: recipes.map((r) => ({ slug: r.slug, title: r.title, tested: r.good?.tested ?? '', install: r.main, lock: r.lock })) },
    asks: { ...about, asks: asksOf },
    broken: { ...about, releases: breakages.map((b) => ({ ...b, errors: [...b.errors], pairs: [...b.pairs] })) },
  };
  for (const pair of pairs) {
    const cells = Object.fromEntries(Object.entries(pair.cells).map(([key, c]) => [key, { near: good(c) && c.fix?.length !== 0 ? undefined : near(pair, key.split('|')[0], key.split('|')[1]), verdict: c.verdict, tested: c.tested, fix: c.fix, error: c.error, step: c.step, reason: c.why ?? c.reason, causes: c.causes?.map((cause) => ({ ...cause, started: c.error !== undefined && cause.error === problem(c.error)?.signature })), lock: c.lock, fixed_lock: c.fixed_lock }]));
    files[`pairs/${pair.name}`] = { ...about, a: pair.a, b: pair.b, cells, needs: needsOf(pair.name) };
    files[`locks/${pair.name}`] = { locks: Object.fromEntries(Object.entries(locksOf(pair.name)).map(([id, pins]) => [id, pins.map(publicPin)])) };
  }
  for (const library of Object.keys(libraries)) files[`pythons/${library}`] = { updated: latestDay, license: about.license, source: about.source, library, newest: newest[library], releases: pythonsOf(library) };
  return Object.entries(files).map(([file, body]) => ({ params: { file }, props: { body } }));
}

export const GET = ({ props }: { props: { body: unknown } }) => new Response(JSON.stringify(props.body), { headers: { 'Content-Type': 'application/json' } });
