/** Proves to Bing and other IndexNow search engines that we may announce pages of this site. */
import { brand } from '../lib/data.ts';

export const getStaticPaths = () => (brand.indexnow ? [{ params: { key: brand.indexnow } }] : []);

export const GET = () => new Response(brand.indexnow);
