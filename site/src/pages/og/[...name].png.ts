/** Preview images for shared links: the pair's real grid, so every page looks different. */
import { createRequire } from 'node:module';
import sharp from 'sharp';
import { axes, brand, count, pairs, type Pair } from '../../lib/data.ts';

const font = createRequire(import.meta.url).resolve('@fontsource-variable/archivo/files/archivo-latin-wdth-normal.woff2');
const colours: Record<string, string> = { works: '#1f9d66', fixable: '#f0af2b', breaks: '#d94848', conflict: '#64748f', unknown: '#2b3d5b' };
const safe = (text: string) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;');

async function words(text: string, size: number, colour: string, width: number) {
  const input = { text: `<span foreground="${colour}">${safe(text)}</span>`, font: `Archivo Bold ${size}`, fontfile: font, rgba: true, width, dpi: 72 };
  return sharp({ text: input }).png().toBuffer();
}

function squares(pair: Pair) {
  const { rows, columns } = axes(pair);
  const size = Math.min(44, Math.floor(500 / rows.length), Math.floor(520 / columns.length));
  const left = 1140 - size * columns.length;
  const top = 315 - (size * rows.length) / 2;
  const cells = rows.flatMap((a, y) => columns.map((b, x) => {
    const cell = pair.cells[`${a}|${b}`];
    return cell ? `<rect x="${left + x * size}" y="${top + y * size}" width="${size - 4}" height="${size - 4}" rx="3" fill="${colours[cell.verdict]}"/>` : '';
  }));
  return { svg: cells.join(''), left };
}

export function getStaticPaths() {
  const star = [...pairs].sort((x, y) => count(Object.values(y.cells), 'breaks') - count(Object.values(x.cells), 'breaks'))[0];
  return [
    { params: { name: 'site' }, props: { pair: star, title: 'Will these AI library versions work together?' } },
    ...pairs.map((pair) => ({ params: { name: `pairs/${pair.slug}` }, props: { pair, title: `Which ${pair.a} versions work with ${pair.b}?` } })),
  ];
}

export async function GET({ props }: { props: { pair: Pair; title: string } }) {
  const { svg, left } = squares(props.pair);
  const tag = '<path d="M72 60h34v44H72L62 94V70z" fill="#1f9d66"/><circle cx="73" cy="82" r="4.5" fill="#0d1727"/>';
  const [title, name] = await Promise.all([words(props.title, 58, '#e8effa', left - 130), words(brand.name, 30, '#e8effa', 500)]);
  const image = await sharp(Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630"><rect width="1200" height="630" fill="#0d1727"/>${tag}${svg}</svg>`))
    .composite([{ input: title, left: 62, top: 190 }, { input: name, left: 122, top: 68 }])
    .png({ palette: true })
    .toBuffer();
  return new Response(new Uint8Array(image), { headers: { 'Content-Type': 'image/png' } });
}
