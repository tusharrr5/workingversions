import { existsSync, readdirSync, readFileSync } from 'node:fs';
import sitemap from '@astrojs/sitemap';
import { defineConfig } from 'astro/config';

const read = (path) => JSON.parse(readFileSync(new URL(`../${path}`, import.meta.url), 'utf8'));
const brand = read('src/compatlab/brand.json');

// Tell search engines when a page really changed: the day its newest test ran.
const tested = {};
const changed = (page, day) => {
  if (day > (tested[page] ?? '')) tested[page] = day;
};
const folder = new URL('../data/pairs/', import.meta.url);
for (const file of existsSync(folder) ? readdirSync(folder) : []) {
  const pair = read(`data/pairs/${file}`);
  const day = Object.values(pair.cells).reduce((latest, c) => (c.tested > latest ? c.tested : latest), '');
  const pages = [`/pairs/${pair.a}-${pair.b}/`, `/libraries/${pair.a}/`, `/libraries/${pair.b}/`, '/', '/pairs/', '/errors/', '/broken/'];
  for (const page of pages) changed(page, day);
}

export default defineConfig({
  site: brand.origin,
  base: brand.base || '/',
  trailingSlash: 'always',
  build: { inlineStylesheets: 'always' },
  integrations: [
    sitemap({
      serialize(item) {
        const day = tested[new URL(item.url).pathname.slice(brand.base.length)];
        return day ? { ...item, lastmod: day } : item;
      },
    }),
  ],
});
