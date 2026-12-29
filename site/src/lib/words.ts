import type { Verdict } from './match.ts';

/** One name per verdict, used everywhere. */
export const names: Record<Verdict, string> = {
  works: 'Works',
  fixable: 'Works with a pin',
  breaks: 'Breaks',
  conflict: 'Will not install',
  unknown: 'No clear answer',
};
export const marks: Record<Verdict, string> = { works: '', fixable: '+', breaks: '×', conflict: '–', unknown: '?' };
export const order: Verdict[] = ['breaks', 'conflict', 'fixable', 'unknown', 'works'];

export const list = (items: string[], word = 'and') => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} ${word} ${items[items.length - 1]}`);
export const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** "101 work as they are, 12 work with an extra pin and 20 break" */
export function tally(cells: { verdict: Verdict }[]) {
  const words: [Verdict, string, string][] = [
    ['works', 'works as it is', 'work as they are'],
    ['fixable', 'works with an extra pin', 'work with an extra pin'],
    ['breaks', 'breaks', 'break'],
    ['conflict', 'will not install', 'will not install'],
    ['unknown', 'has no clear answer', 'have no clear answer'],
  ];
  const counted = words.map(([verdict, one, many]) => [cells.filter((cell) => cell.verdict === verdict).length, one, many] as const);
  return list(counted.filter(([n]) => n).map(([n, one, many]) => `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`));
}
export const install = (pins: string[]) => `uv pip install ${pins.map((pin) => `"${pin}"`).join(' ')}`;
export const cut = (text: string, length: number) => (text.length <= length ? text : `${text.slice(0, length).replace(/\s+\S*$/, '')}…`);
