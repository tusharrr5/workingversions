/** Understand what someone pasted and find the matching test results. No page code in here, so it is easy to test. */

export type Verdict = 'works' | 'fixable' | 'breaks' | 'conflict' | 'unknown';
export interface Pin { name: string; version: string }
export interface Result { verdict: Verdict; fix?: string[]; error?: string; reason?: string; step?: string; tested: string; near?: Record<string, string>; causes?: { package: string; first_bad: string; released: string }[] }
export interface Index { libraries: Record<string, string[]>; pairs: { a: string; b: string }[] }
export interface KnownError { slug: string; message: string; final: string; fix: string[] }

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

/** Versions from a requirements file, `pip freeze`, `pip list` or a plain sentence. */
export function readVersions(text: string, known: string[]): Pin[] {
  const found = new Map<string, string>();
  for (const [, name, version] of text.matchAll(/^name = "([\w.-]+)"\r?\nversion = "([^"]+)"/gm)) found.set(normal(name), version);
  for (const [, name, version] of text.matchAll(/^\s*["']?([A-Za-z][\w.-]*)(?:\[[^\]]*\])?\s*===?\s*v?(\d[\w.+]*)/gm)) found.set(normal(name), version);
  for (const name of [...known, ...Object.keys(NICKNAMES)]) {
    const spelled = name.split('-').join('[-_.\\s]?');
    const near = new RegExp(`(?<![\\w.-])${spelled}(?:\\[[^\\]]*\\])?(?:\\s*={1,3}\\s*|\\s*[@:]\\s*|\\s+(?:version\\s+)?)v?(\\d+(?:\\.\\w+)*)`, 'i').exec(text);
    if (near && !found.has(normal(name))) found.set(normal(name), near[1]);
  }
  return [...found].map(([name, version]) => ({ name, version }));
}

/** The tested version that answers for this one: the same version, or one from the same minor release. */
export function closest(version: string, tested: string[]): string | undefined {
  return tested.find((t) => compare(t, version) === 0) ?? tested.find((t) => minor(t) === minor(version)) ?? (/^\d+$/.test(version) ? [...tested].sort((x, y) => compare(y, x)).find((t) => t.split('.')[0] === version) : undefined);
}

export function satisfies(version: string, rule: string): boolean {
  const [, , sign, limit] = /^([\w.-]+?)(==|<)(.+)$/.exec(rule) ?? [];
  if (!sign) return false;
  return sign === '<' ? compare(version, limit) < 0 : compare(version, limit) === 0;
}

/** Pairs we can say something about, and the ones we have no test for. */
export function plan(pins: Pin[], index: Index) {
  const has = new Map(pins.map((pin) => [pin.name, pin.version]));
  const known: { a: string; b: string; key: string; asked: [string, string] }[] = [];
  const missing: { a: string; b: string; asked: [string, string] }[] = [];
  for (const { a, b } of index.pairs) {
    if (!has.has(a) || !has.has(b)) continue;
    const asked: [string, string] = [has.get(a)!, has.get(b)!];
    const [va, vb] = [closest(asked[0], index.libraries[a]), closest(asked[1], index.libraries[b])];
    if (va && vb) known.push({ a, b, key: `${va}|${vb}`, asked });
    else missing.push({ a, b, asked });
  }
  return { known, missing };
}

/** A set that needs a pin is fine when the pasted versions already include that pin. */
export function settle(result: Result, pins: Pin[]): Result {
  if (result.verdict !== 'fixable' || !result.fix?.length) return result;
  const has = new Map(pins.map((pin) => [pin.name, pin.version]));
  const done = result.fix.every((rule) => { const version = has.get(normal(/^[\w.-]+?(?=[=<])/.exec(rule)?.[0] ?? '')); return version && satisfies(version, rule); });
  return done ? { ...result, verdict: 'works', fix: [] } : result;
}

const bare = (text: string) => text.toLowerCase().replace(/(?:\/[^\s'"():,]+)+/g, ' ').replace(/\d+(?:\.\w+)+/g, '#').replace(/[^a-z0-9_#]+/g, ' ').trim();

/** Known errors that appear in the pasted text, best match first. */
export function findErrors(text: string, errors: KnownError[]): { error: KnownError; exact: boolean }[] {
  const pasted = ` ${bare(text)} `;
  const words = new Set(pasted.split(' '));
  return errors
    .map((error) => {
      const lines = [error.message, error.final].map((line) => bare(line.split('\n')[0])).filter((line) => line.length > 8);
      const exact = lines.some((line) => pasted.includes(` ${line} `));
      const wanted = [...new Set(lines[0]?.split(' ') ?? [])];
      const share = wanted.length > 2 ? wanted.filter((word) => words.has(word)).length / wanted.length : 0;
      return { error, exact, score: exact ? 1 + (lines[0]?.length ?? 0) / 1000 : share };
    })
    .filter(({ score }) => score >= 0.8)
    .sort((x, y) => y.score - x.score)
    .slice(0, 3)
    .map(({ error, exact }) => ({ error, exact }));
}
