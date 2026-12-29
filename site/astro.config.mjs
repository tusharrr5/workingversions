import { existsSync, readdirSync, readFileSync } from 'node:fs';
import sitemap from '@astrojs/sitemap';
import { defineConfig } from 'astro/config';

const read = (path) => JSON.parse(readFileSync(new URL(`../${path}`, import.meta.url), 'utf8'));
const brand = read('src/compatlab/brand.json');

// Tell search engines when a page really changed: the day its newest test ran.
const tested = {};
const folder = new URL('../data/pairs/', import.meta.url);
for (const file of existsSync(folder) ? readdirSync(folder) : []) {
  const pair = read(`data/pairs/${file}`);
  tested[`/pairs/${pair.a}-${pair.b}/`] = Object.values(pair.cells).reduce((day, c) => (c.tested > day ? c.tested : day), '');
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
