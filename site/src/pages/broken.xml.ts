import { absolute, brand, breakages, title } from '../lib/data.ts';

const safe = (text: string) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
export function GET() {
  const items = breakages.slice(0, 50).map((b) => `<item><title>${safe(`${b.package} ${b.version} broke ${b.sets} tested ${b.sets === 1 ? 'set' : 'sets'}`)}</title><link>${absolute('/broken/')}#${b.package}-${b.version}</link><guid isPermaLink="false">${b.package}-${b.version}</guid><pubDate>${new Date(b.released).toUTCString()}</pubDate><description>${safe(`The last good version of ${title(b.package)} is ${b.last_good}.`)}</description></item>`);
  return new Response(`<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>${brand.name}: what broke</title><link>${absolute('/broken/')}</link><description>AI library releases that broke sets we test</description>${items.join('')}</channel></rss>`, { headers: { 'Content-Type': 'application/rss+xml' } });
}
