/** A map of the site for language models. */
import { absolute, allCells, brand, headline, latestDay, pairs, recipes, seen } from '../lib/data.ts';
import { remedy } from '../lib/match.ts';

export function GET() {
  const lines = [
    `# ${brand.name}`,
    '',
    `> Tested answers to "which versions of these Python AI libraries work together?". ${allCells.length} sets were installed and run on Linux x86-64 with Python 3.12 and the CPU build of PyTorch. Last update: ${latestDay}.`,
    '',
    'Verdicts: works, fixable (works after adding the listed pins), breaks (installs, then fails), conflict (the installer refuses), unknown (no claim).',
    '',
    '## JSON API',
    '',
    `- [Index](${absolute('/api/v1/index.json')}): tested versions per library and the list of pairs`,
    `- Results for one pair: ${absolute('/api/v1/pairs/{a}--{b}.json')}, where cells are keyed "{version of a}|{version of b}"`,
    `- [Errors](${absolute('/api/v1/errors.json')}): known errors, causes and proven fixes`,
    `- Python versions of every release: ${absolute('/api/v1/pythons/{library}.json')}, per system, read from the files on PyPI`,
    `- [Working sets](${absolute('/api/v1/recipes.json')}): sets that pass today, with exact versions`,
    '',
    '## Python versions',
    '',
    `- [Which Python version to use](${absolute('/python-versions/')}): which Python can install the newest release of each library, and which releases an older Python can take`,
    '',
    '## Library pairs',
    '',
    ...pairs.map((pair) => `- [${pair.a} and ${pair.b}](${absolute(`/pairs/${pair.slug}/`)})`),
    '',
    '## Working sets',
    '',
    ...recipes.filter((r) => r.good).map((r) => `- [${r.title}](${absolute(`/recipes/${r.slug}/`)}): ${r.main.join(' ')}`),
    '',
    '## Errors with a tested fix',
    '',
    `- [No matching distribution found for torch](${absolute('/errors/no-matching-distribution/')}): which releases each Python version can install, on Linux, Windows and Mac`,
    ...seen.map((p) => `- [${headline(p)}](${absolute(`/errors/${p.slug}/`)}): ${remedy(p.fixes[0]?.fix ?? [])}`),
    '',
  ];
  return new Response(lines.join('\n'));
}
