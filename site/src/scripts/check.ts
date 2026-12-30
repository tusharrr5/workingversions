/** The checker on the home page and the clickable grids. */
import { allows, apart, choose, closest, compare, extras, findErrors, inWords, lookUp, looseNames, notFound, othersIn, ownIndex, pairsIn, perLine, pythonHelp, pythonLines, readVersions, remedy, ruleOf, settle, type Around, type Asks, type Index, type KnownError, type Needs, type NotFound, type Pin, type Python, type Result, SYSTEMS, normal } from '../lib/match.ts';
import { list, names, order } from '../lib/words.ts';

const { base = '', repo = '', build = '' } = document.body.dataset;
const files = new Map<string, Promise<any>>();
function get<T>(path: string): Promise<T> {
  if (!files.has(path)) {
    const file = fetch(`${base}/api/v1/${path}?v=${build}`).then((reply) => { if (!reply.ok) throw new Error(String(reply.status)); return reply.json(); });
    file.catch(() => files.delete(path));
    files.set(path, file);
  }
  return files.get(path)!;
}

type Child = Node | string | false | undefined;
function el(tag: string, attributes: Record<string, string> = {}, ...children: Child[]) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children.filter((child): child is Node | string => Boolean(child)));
  return node;
}
const command = (text: string) => el('div', { class: 'command' }, el('code', {}, ...text.split(/(\s+)/).map((part) => (part.trim() && part.length < 26 ? el('span', {}, part) : part))), el('button', { type: 'button', 'data-copy': text }, 'Copy'));
const request = (a: string, va: string, b: string, vb: string) =>
  `https://github.com/${repo}/issues/new?template=test-request.yml&title=${encodeURIComponent(`Test ${a} ${va} with ${b} ${vb}`)}&versions=${encodeURIComponent(`${a}==${va}\n${b}==${vb}`)}`;

interface Shown { a: string; b: string; va: string; vb: string; result: Result; asked?: [string, string]; onGrid?: boolean; /** We never test these two together. */ strangers?: boolean }
function answer({ a, b, va, vb, result, asked, onGrid, strangers }: Shown) {
  const { verdict, fix = [], error, reason, step, tested, near = {}, causes = [] } = result;
  const pins = [`${a}==${va}`, `${b}==${vb}`];
  const card = el('section', { class: 'answer', 'data-v': verdict }, el('span', { class: 'tag', 'data-v': verdict }, names[verdict]), el('h2', {}, `${a} ${asked?.[0] ?? va} with ${b} ${asked?.[1] ?? vb}`));
  if (asked && (asked[0] !== va || asked[1] !== vb)) card.append(el('p', { class: 'soft' }, `Based on our test of ${a} ${va} with ${b} ${vb}, from the same minor releases.`));
  if (verdict === 'works') card.append(el('p', {}, `They installed together and passed the test on ${tested}.`), command(`uv pip install ${pins.map((p) => `"${p}"`).join(' ')}`));
  if (verdict === 'fixable') {
    card.append(el('p', {}, fix.length ? `They install, then fail when you ${step}. Add ${fix.join(' and ')} and they pass.` : `They install, then fail when you ${step}. An older set of packages around them passes. Download it below.`));
    if (fix.length) card.append(command(`uv pip install ${[...pins, ...fix].map((p) => `"${p}"`).join(' ')}`));
  }
  const culprit = causes.find((cause) => cause.started);
  if (verdict === 'breaks') card.append(el('p', {}, `They install, then fail when you ${step}. ${culprit ? `This started with ${culprit.package} ${culprit.first_bad}. ` : ''}We found no extra pin that fixes it.`));
  if (verdict === 'conflict') card.append(el('p', {}, 'The installer refuses this set.'), el('p', {}, reason ?? ''));
  if (!tested) card.append(el('p', { class: 'soft' }, 'The packages themselves ask for this, so we know it without a test of our own.'));
  if (verdict === 'unknown') card.append(el('p', {}, error ? 'This set failed our test, but we cannot blame the pair.' : 'We could not test this set fairly, so we make no claim.'), el('p', { class: 'soft' }, reason ?? ''));
  if (verdict === 'breaks' || verdict === 'conflict' || verdict === 'unknown') {
    const blamed = causes.map((cause) => cause.package);
    const swaps = [[a, va, b, near[b]], [b, vb, a, near[a]]].filter(([, , change, version]) => version && !blamed.includes(change)).map(([keep, version, change, to]) => [`${keep}==${version}`, `${change}==${to}`]);
    // The agent proved this one in a clean install: the older library as it is, with the releases that broke it held back.
    if (blamed.length) swaps.unshift([...pins.filter((_, i) => !blamed.includes([a, b][i])), ...causes.map((cause) => `${cause.package}<${cause.first_bad}`)]);
    if (swaps.length) card.append(el('p', {}, swaps.length > 1 ? 'Either of these works:' : 'This works:'));
    for (const swap of swaps) card.append(command(`uv pip install ${swap.map((p) => `"${p}"`).join(' ')}`));
  }
  const allowed = Object.entries(result.fits ?? {}).map(([change, to]) => (change === a ? [`${a}==${to}`, pins[1]] : [pins[0], `${b}==${to}`]));
  if (allowed.length) card.append(el('p', {}, allowed.length > 1 ? 'Either of these fits what both packages ask for. We have not run them:' : 'This fits what both packages ask for. We have not run it:'));
  for (const set of allowed) card.append(command(`uv pip install ${set.map((p) => `"${p}"`).join(' ')}`));
  const links = el('p', { class: 'links' });
  if (error && verdict !== 'unknown') links.append(el('a', { href: `${base}/errors/${error}/` }, 'See the error and the proof'));
  if (strangers) links.append(...[a, b].map((name) => el('a', { href: `${base}/libraries/${name}/` }, `See what ${name} works with`)));
  else if (!onGrid) links.append(el('a', { href: `${base}/pairs/${a}-${b}/${tested ? `#${va}+${vb}` : ''}` }, `All ${a} and ${b} versions`));
  if (onGrid && (verdict === 'works' || verdict === 'fixable')) {
    const button = el('button', { type: 'button', class: 'plain' }, 'Download the exact versions');
    button.addEventListener('click', () => download(a, b, va, vb));
    links.append(button);
  }
  if (links.childNodes.length) card.append(links);
  return card;
}

async function download(a: string, b: string, va: string, vb: string) {
  const [pair, locks] = await Promise.all([get<any>(`pairs/${a}--${b}.json`), get<any>(`locks/${a}--${b}.json`)]);
  const cell = pair.cells[`${va}|${vb}`];
  const lines: string[] = locks.locks[cell.fixed_lock ?? cell.lock] ?? [];
  const text = lines.map((line) => line.replace(/\+.*$/, '')).join('\n') + '\n';
  const link = el('a', { href: URL.createObjectURL(new Blob([text], { type: 'text/plain' })), download: `requirements-${a}-${va}-${b}-${vb}.txt` });
  link.click();
}

/** A package that pip or uv could not find: what it has files for, and what this Python can take instead. */
async function noFile(one: NotFound, index: Index) {
  const library = normal(one.name);
  const known = library in index.libraries;
  const help = known ? pythonHelp((await get<{ releases: Record<string, Python> }>(`pythons/${library}.json`)).releases, one.rule, one.listed) : undefined;
  const gone = help && !help.version && one.rule.startsWith('==');
  const card = el('section', { class: 'answer', 'data-v': 'conflict' }, el('span', { class: 'tag', 'data-v': 'conflict' }, names.conflict),
    el('h2', {}, gone ? `There is no ${library} ${one.rule.slice(2)} on PyPI` : `No file of ${one.name}${one.rule} fits your Python or your computer`));
  const say = (...text: Child[]) => card.append(el('p', {}, ...text));
  if (library !== one.name) say(`The package is called ${library}, not ${one.name}.`);
  const server = ownIndex(library, one.rule);
  if (server) say('PyPI has no such builds. PyTorch keeps them on its own server, which the command below adds.');
  if (help?.version && Object.keys(help.python).length) {
    say(`${library} ${help.version} has files for:`);
    card.append(el('ul', {}, ...pythonLines(help.python).map((line) => el('li', {}, line)), ...Object.entries(help.last).map(([system, [last, spans]]) => el('li', { class: 'soft' }, `${SYSTEMS[system]}: the last one was ${library} ${last} (Python ${inWords(spans)})`))));
    const [first, newest] = help.fits;
    if (first) say(`${help.yours ? `The versions in your error show that this is Python ${help.yours}. It` : 'Your Python'} can take ${library} ${first}${first === newest ? '' : ` to ${newest}`}.`);
    const wanted = server ? `${library}${one.rule}` : `${library}==${help.version}`;
    say(`To get ${wanted.replace('==', ' ')}, use Python ${help.use}:`);
    card.append(command(`uv venv --python ${help.use}`), command(`uv pip install "${wanted}"${server && ` --extra-index-url ${server}`}`));
  } else if (help?.version) say(`${library} ${help.version} has no ready-made files, only its source code.`);
  else if (!known) say('pip and uv say this when none of the files of a package fit. Usually your Python is too new or too old for it.');
  if (help?.near.length) say(`The closest ${help.near.length > 1 ? 'releases are' : 'release is'} ${help.near.join(' and ')}.`);
  card.append(el('p', { class: 'links' }, known && el('a', { href: `${base}/libraries/${library}/#python` }, `Which ${library} each Python can install`), el('a', { href: `${base}/errors/no-matching-distribution/` }, 'What else causes this error')));
  return card;
}

const note = (heading: string, ...rest: Child[]) => el('section', { class: 'answer' }, el('h2', {}, heading), ...rest);

/** Sets without a result of their own, and what the tested sets around each one say. */
function untested(sets: { a: string; b: string; asked: [string, string]; near?: Around }[]) {
  const rows = sets.map(({ a, b, asked, near }) => {
    const span = (place: number) => (near!.from[place] === near!.to[place] ? near!.from[place] : `${near!.from[place]} to ${near!.to[place]}`);
    const where = near && ` (${a} ${span(0)} with ${b} ${span(1)}).`;
    const those = near?.from.join() === near?.to.join() ? 'the closest set we tested' : 'every set we tested around it';
    const guess = near && { works: `It probably works, because ${those} does`, fixable: `It probably works after you ${remedy(near.fix)}, like ${those}`, breaks: `It probably fails, because ${those} does`, conflict: '', unknown: 'The sets we tested around it disagree' }[near.verdict];
    return [el('h2', {}, `${a} ${asked[0]} with ${b} ${asked[1]}`), el('p', {}, guess ? `${guess}${where} ` : 'We have nothing close to it yet. ', el('a', { href: request(a, asked[0], b, asked[1]) }, 'Ask for this test'))];
  });
  return el('section', { class: 'answer' }, el('span', { class: 'tag', 'data-v': 'unknown' }, 'Not tested yet'), ...rows.flat(), el('p', { class: 'soft' }, 'If you ask for a test, the agent runs it and replies on GitHub, usually within a few minutes.'));
}

interface Recipe { slug: string; title: string; tested: string; install: string[] }
/** Libraries without an exact version. We cannot check those, but we can say which versions passed together. */
async function unpinned(text: string, loose: string[], pins: Pin[], index: Index) {
  const card = note(`No exact version for ${loose.join(', ')}`);
  const say = (soft: boolean, ...words: Child[]) => card.append(el('p', soft ? { class: 'soft' } : {}, ...words));
  // What somebody already has comes first, so that the rest has to fit it.
  const rules: Record<string, string> = {};
  const others: string[] = [];
  for (const { name, version } of pins.filter((pin) => pin.name in index.libraries)) {
    const [tested = version] = closest(version, index.libraries[name]);
    rules[name] = `==${tested.split('+')[0]}`;
    if (compare(tested, version)) others.push(`We tested ${name} ${tested}, not ${version}.`);
  }
  for (const name of loose) rules[name] = ruleOf(text, name);
  const wanted = Object.keys(rules);
  const ours = index.pairs.filter(({ a, b }) => a in rules && b in rules);
  const alone = wanted.filter((name) => !ours.some(({ a, b }) => a === name || b === name));
  const readable = wanted.every((name) => !rules[name] || allows('1.0.0', rules[name]) !== undefined);
  if (ours.length && readable) {
    const [{ recipes }, { asks }, ...pairs] = await Promise.all([get<{ recipes: Recipe[] }>('recipes.json'), get<{ asks: Asks }>('asks.json'), ...ours.map(async ({ a, b }) => ({ a, b, ...(await get<{ cells: Record<string, Result>; needs: Needs }>(`pairs/${a}--${b}.json`)) }))]);
    const fits = (pin: string) => { const [name, version] = pin.split('=='); return name in rules && (!rules[name] || allows(version, rules[name])); };
    const whole = wanted.length > 2 ? recipes.filter((recipe) => recipe.tested && recipe.install.filter(fits).length === wanted.length).sort((x, y) => x.install.length - y.install.length)[0] : undefined;
    const linked = Object.fromEntries(wanted.filter((name) => !alone.includes(name)).map((name) => [name, rules[name]]));
    const exact = whole ? undefined : choose(linked, index.libraries, pairs, asks);
    const install = (set: Record<string, string> = {}) => Object.entries(set).map(([name, version]) => `${name}==${version}`);
    const pinned = whole || exact ? undefined : choose(linked, index.libraries, pairs, asks, 'pinned');
    const close = whole || exact || pinned ? undefined : choose(linked, index.libraries, pairs, asks, 'close');
    const extra = pinned ? extras(pinned, pairs) : [];
    const set = whole ? whole.install.filter(fits) : install(exact ?? pinned ?? close);
    if (set.length) {
      say(false, `So we looked for the newest versions ${set.length === 2 || whole ? 'that passed our test together' : 'where every pair passed our test'}:`);
      card.append(command(`uv pip install ${[...set, ...extra].map((pin) => `"${pin}"`).join(' ')}`));
      if (extra.length) say(true, `They need ${list(extra)}. Without ${extra.length > 1 ? 'these pins' : 'this pin'} they install, then fail.`);
      if (whole) say(true, `They passed on ${whole.tested}, as part of the set `, el('a', { href: `${base}/recipes/${whole.slug}/` }, whole.title), '.');
      else if (close) say(true, 'For some of these we ran a close version and not exactly this one.');
      if (others.length) say(true, others.join(' '));
    } else {
      const fresh = install(pins.length ? choose(Object.fromEntries(Object.keys(linked).map((name) => [name, loose.includes(name) ? rules[name] : ''])), index.libraries, pairs, asks) : undefined);
      say(false, `We have no versions where every pair of your list passed.${fresh.length ? ' If you may change what you have, this is the newest set that did:' : ''}`);
      if (fresh.length) card.append(command(`uv pip install ${fresh.map((pin) => `"${pin}"`).join(' ')}`));
    }
    if (alone.length) say(true, `We do not test ${alone.join(' or ')} with the rest of your list.`);
  } else say(false, 'Your list gives a range or no version there, so we did not check it.');
  say(false, 'To check what you really have, paste the output of pip freeze.');
  if (wanted.length === 1) card.append(el('p', { class: 'links' }, el('a', { href: `${base}/libraries/${wanted[0]}/` }, `See what ${wanted[0]} works with`)));
  return card;
}

async function check(text: string): Promise<HTMLElement[]> {
  const [index, book] = await Promise.all([get<Index>('index.json'), get<{ errors: KnownError[] }>('errors.json')]);
  const pins: Pin[] = readVersions(text, Object.keys(index.libraries));
  const looksLikeError = /error|exception|traceback|cannot import|no module|unexpected keyword/i.test(text);
  const cards: HTMLElement[] = await Promise.all(notFound(text).slice(0, 4).map((one) => noFile(one, index)));
  for (const { error, exact } of looksLikeError || pins.length < 2 ? findErrors(text, book.errors) : []) {
    cards.push(el('section', { class: 'answer', 'data-v': error.fix.length ? 'fixable' : 'breaks' },
      el('span', { class: 'tag', 'data-v': error.fix.length ? 'fixable' : 'breaks' }, exact ? 'We know this error' : 'This looks close'),
      el('h2', {}, error.message.split('\n')[0]),
      Boolean(error.started_with?.length) && el('p', {}, `In our tests it started with ${error.started_with!.join(' or ')}.`),
      error.fix.length > 0 && el('p', {}, `What fixed it: ${remedy(error.fix)}.`),
      error.fix.length > 0 && command(`uv pip install ${error.fix.map((p) => `"${p}"`).join(' ')}`),
      el('p', {}, el('a', { href: `${base}/errors/${error.slug}/` }, 'See which versions cause it'))));
  }
  const found: Shown[] = [];
  const missing: { a: string; b: string; asked: [string, string]; near?: Around }[] = [];
  await Promise.all(pairsIn(pins, index).map(async ({ a, b, asked }) => {
    const { cells, needs } = await get<{ cells: Record<string, Result>; needs: Needs }>(`pairs/${a}--${b}.json`);
    const { key, refused, around: near } = lookUp(cells, { [a]: asked[0], [b]: asked[1] }, needs);
    const [va, vb] = key?.split('|') ?? asked;
    if (key) found.push({ a, b, va, vb, asked, result: settle(cells[key], pins) });
    else if (refused) found.push({ a, b, va, vb, asked, result: { ...refused, tested: '' } });
    else missing.push({ a, b, asked, near });
  }));
  const others = othersIn(pins, index);
  const { asks } = others.length ? await get<{ asks: Asks }>('asks.json') : { asks: {} };
  for (const two of others) {
    const reason = apart(asks, two);
    const [[a, va], [b, vb]] = Object.entries(two);
    if (reason) found.push({ a, b, va, vb, result: { verdict: 'conflict', reason, tested: '' }, strangers: true });
  }
  const place = (item: { a: string; b: string }) => index.pairs.findIndex(({ a, b }) => a === item.a && b === item.b);
  found.sort((x, y) => order.indexOf(x.result.verdict) - order.indexOf(y.result.verdict) || place(x) - place(y));
  missing.sort((x, y) => place(x) - place(y));
  const fine = found.filter((item) => item.result.verdict === 'works');
  cards.push(...found.filter((item) => item.result.verdict !== 'works' || found.length < 3).map(answer));
  if (found.length >= 3 && fine.length) {
    cards.push(el('section', { class: 'answer', 'data-v': 'works' }, el('span', { class: 'tag', 'data-v': 'works' }, fine.length === 1 ? '1 pair works' : `${fine.length === found.length && !missing.length ? 'All ' : ''}${fine.length} pairs work`),
      el('ul', {}, ...fine.map(({ a, b, va, vb, asked: [x, y] = [va, vb] }) => el('li', {}, `${a} ${x} with ${b} ${y}`, (x !== va || y !== vb) && el('span', { class: 'soft' }, `, based on our test of ${a} ${va} with ${b} ${vb}`))))));
  }
  if (missing.length) cards.push(untested(missing.slice(0, 8)));
  const lines = perLine(text, Object.keys(index.libraries));
  const loose = looksLikeError ? [] : looseNames(lines, Object.keys(index.libraries), pins);
  if (loose.length) cards.push(await unpinned(lines, loose, pins, index));
  if (!cards.length) {
    cards.push(pins.length ? note('We need two libraries that we test together', el('p', {}, `We read ${pins.map((p) => `${p.name} ${p.version}`).join(', ')}. Add another library, such as torch or transformers.`), el('p', {}, pins.length === 1 && pins[0].name in index.libraries ? el('a', { href: `${base}/libraries/${pins[0].name}/` }, `See what ${pins[0].name} works with`) : el('a', { href: `${base}/pairs/` }, 'See every pair we test')))
      : note(looksLikeError ? 'We have not seen this error in our tests' : 'We could not find any versions in that', el('p', {}, looksLikeError ? 'Paste your versions as well, from pip freeze, and we can check those.' : 'Try something like "transformers 4.44.2, huggingface-hub 2.8.0", or paste your requirements file.')));
  }
  return cards;
}

const form = document.querySelector<HTMLFormElement>('form[data-checker]');
if (form) {
  const box = form.querySelector('textarea')!;
  const button = form.querySelector('button')!;
  const place = document.querySelector<HTMLElement>('[data-results]')!;
  const go = async () => {
    if (!box.value.trim()) { box.focus(); return; }
    button.disabled = true;
    try { place.replaceChildren(...(await check(box.value))); } catch { place.replaceChildren(note('We could not load the test results', el('p', {}, 'Check your connection and press Check again.'))); }
    button.disabled = false;
    const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
    place.firstElementChild?.scrollIntoView({ block: 'nearest', behavior: calm ? 'auto' : 'smooth' });
  };
  form.addEventListener('submit', (event) => { event.preventDefault(); void go(); });
  box.addEventListener('keydown', (event) => { if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) void go(); });
  box.addEventListener('focus', () => void get('index.json').catch(() => {}), { once: true });
  for (const example of document.querySelectorAll<HTMLButtonElement>('[data-example]')) example.addEventListener('click', () => { box.value = example.dataset.example!; void go(); });
  const asked = new URLSearchParams(location.search).get('q');
  if (asked) { box.value = asked; void go(); }
}

for (const grid of document.querySelectorAll<HTMLElement>('[data-grid]')) {
  const { a = '', b = '', grid: name = '' } = grid.dataset;
  const place = grid.querySelector<HTMLElement>('[data-answers]')!;
  const pick = async (cell: HTMLButtonElement, move = false) => {
    const [va, vb] = cell.dataset.key!.split('|');
    grid.querySelectorAll('[aria-pressed="true"]').forEach((old) => old.setAttribute('aria-pressed', 'false'));
    grid.querySelectorAll('.lit').forEach((old) => old.classList.remove('lit'));
    cell.setAttribute('aria-pressed', 'true');
    grid.querySelector(`[data-row="${va}"]`)?.classList.add('lit');
    grid.querySelector(`[data-col="${vb}"]`)?.classList.add('lit');
    try {
      const pair = await get<{ cells: Record<string, Result> }>(`pairs/${name}.json`);
      place.replaceChildren(answer({ a, b, va, vb, result: pair.cells[`${va}|${vb}`], onGrid: true }));
    } catch { place.replaceChildren(note('We could not load this result', el('p', {}, 'Check your connection and pick the square again.'))); }
    if (move) cell.scrollIntoView({ block: 'center', inline: 'center' });
  };
  grid.addEventListener('click', (event) => {
    const cell = (event.target as Element).closest<HTMLButtonElement>('button[data-key]');
    if (!cell) return;
    history.replaceState(null, '', `#${cell.dataset.key!.replace('|', '+')}`);
    void pick(cell);
  });
  grid.addEventListener('keydown', (event) => {
    const cell = (event.target as Element).closest<HTMLButtonElement>('button[data-key]');
    const [down, across] = ({ ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] } as Record<string, number[]>)[event.key] ?? [];
    if (!cell || down === undefined) return;
    const row = cell.closest('tr')!;
    const column = [...row.children].indexOf(cell.closest('td')!);
    const next = (row.parentElement!.children[[...row.parentElement!.children].indexOf(row) + down]?.children[column + across] as HTMLElement | undefined)?.querySelector<HTMLButtonElement>('button');
    if (next) { event.preventDefault(); next.focus(); }
  });
  const wanted = decodeURIComponent(location.hash.slice(1)).replace('+', '|');
  const cell = wanted.includes('|') ? grid.querySelector<HTMLButtonElement>(`[data-key="${CSS.escape(wanted)}"]`) : null;
  if (cell) void pick(cell, true);
}
