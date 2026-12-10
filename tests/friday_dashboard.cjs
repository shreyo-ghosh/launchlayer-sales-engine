'use strict';
// Click-through test for docs/friday-next/index.html. Runs the page's inline
// script in a vm context with a small DOM (friday_dom.cjs) against the mock
// backend (friday_mock.js), which enforces chat.py / manager.py field sets.
// Usage: node tests/friday_dashboard.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createHash, webcrypto} = require('node:crypto');
const {parseHTML, MemoryStorage, FakeFile, Event} = require('./friday_dom.cjs');
const {createMock} = require('./friday_mock.js');

const ROOT = path.resolve(__dirname, '..');
const HTML = fs.readFileSync(process.env.FRIDAY_HTML || path.join(ROOT, 'docs/friday-next/index.html'), 'utf8');
const CONFIG = JSON.parse(fs.readFileSync(path.join(ROOT, 'docs/friday-next/config.json'), 'utf8'));
const SCRIPTS = [...HTML.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const SCRIPT = SCRIPTS[0];
const CHAT_PY = fs.readFileSync(path.join(ROOT, 'friday-next/chat.py'), 'utf8');
const FURY_PY = fs.readFileSync(path.join(ROOT, 'nick-fury/manager.py'), 'utf8');

const sleep = ms => new Promise(r => setTimeout(r, ms));
const sha256 = s => createHash('sha256').update(s).digest('hex');
const norm = s => String(s).replace(/\s+/g, ' ').trim();
const istDate = (ms = Date.now()) => new Date(ms + 19800000).toISOString().slice(0, 10);
const addDays = n => istDate(Date.now() + n * 86400000);
const localInput = (ms = Date.now()) => new Date(ms - new Date(ms).getTimezoneOffset() * 60000).toISOString().slice(0, 16);
function withOffset(v) { const d = new Date(v), off = -d.getTimezoneOffset(), a = Math.abs(off), p = n => String(n).padStart(2, '0'); return v + ':00' + (off >= 0 ? '+' : '-') + p(Math.floor(a / 60)) + ':' + p(a % 60); }
const HEX64 = /^[0-9a-f]{64}$/;
const actionOf = init => { try { return JSON.parse(init.body).action; } catch { return null; } };
const FORBIDDEN_KEYS = ['send_authorized', 'publish_authorized'];

const ALL_PAGES = [];
const unhandled = [];
process.on('unhandledRejection', e => unhandled.push(e));

async function boot(o = {}) {
  const doc = parseHTML(HTML);
  const page = new URL(CONFIG.redirect);
  const mock = createMock({redirect: o.redirect ?? page.origin + page.pathname, ...o.mock});
  for (const a of o.fail || []) mock.state.fail.add(a);
  const loc = {
    origin: page.origin, pathname: page.pathname,
    search: o.search ?? '?code=mockcode&state=mockstate', hash: o.hash ?? '#today', assigned: [],
    get href() { return this.origin + this.pathname + this.search + this.hash; },
    assign(u) { this.assigned.push(String(u)); },
  };
  const history = {replaceState(s, t, u) { const x = new URL(u, loc.href); loc.pathname = x.pathname; loc.search = x.search; loc.hash = x.hash; }};
  const sessionStorage = new MemoryStorage();
  if (o.seed !== false) sessionStorage.setItem('friday.next.pkce', JSON.stringify({verifier: 'mockverifier', state: 'mockstate', nonce: 'mocknonce', at: Date.now(), ...o.seedOverride}));
  let inflight = 0;
  const fetchLog = [];
  const fetchImpl = async (url, init) => {
    inflight++;
    fetchLog.push(String(url));
    try {
      if (o.intercept) { const r = await o.intercept(String(url), init, mock); if (r) return r; }
      return await mock.fetch(url, init);
    } finally { inflight--; }
  };
  const consoleErrors = [];
  const intervals = [];
  const ctx = {
    document: doc, location: loc, history, sessionStorage, localStorage: new MemoryStorage(),
    fetch: fetchImpl, crypto: webcrypto, TextEncoder, TextDecoder, URL, URLSearchParams, atob, btoa, Intl, Blob,
    console: {log() {}, info() {}, debug() {}, warn: (...a) => consoleErrors.push(a.map(String).join(' ')), error: (...a) => consoleErrors.push(a.map(x => x && x.stack || String(x)).join(' '))},
    setTimeout: (fn, ms, ...a) => { const t = setTimeout(fn, ms, ...a); t.unref(); return t; },
    clearTimeout, setInterval: (fn, ms) => { intervals.push({fn, ms}); return intervals.length; }, clearInterval() {},
    navigator: {language: 'en-IN'}, HTMLCanvasElement: function HTMLCanvasElement() {},
  };
  const windowListeners = {};
  ctx.addEventListener = (type, fn) => { (windowListeners[type] ||= []).push(fn); };
  ctx.removeEventListener = () => {};
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(SCRIPT, ctx, {filename: 'friday-next/index.html#inline'});
  const $ = id => { const n = doc.getElementById(id); if (!n) throw new Error('No element #' + id); return n; };
  const node = x => typeof x === 'string' ? $(x) : x;
  const spaced = n => n.nodeType === 3 ? n.data : n.childNodes.map(spaced).join(' ');
  const txt = x => norm(spaced(node(x)));
  const peek = expr => JSON.parse(vm.runInContext('JSON.stringify(' + expr + ')', ctx) ?? 'null');
  const visible = n => {
    for (let c = n, prev = null; c && c.nodeType === 1; prev = c, c = c.parentNode) {
      if (c.hidden) return false;
      if (c.localName === 'dialog' && !c.open) return false;
      if (c.localName === 'details' && !c.open && !(prev && prev.localName === 'summary')) return false;
    }
    return true;
  };
  async function settle(maxMs = 4000, allowInflight = 0) {
    let quiet = 0, lastM = -1, lastC = -1;
    const end = Date.now() + maxMs;
    while (Date.now() < end) {
      await sleep(2);
      const m = doc._mutations, c = fetchLog.length;
      if (m === lastM && c === lastC && inflight <= allowInflight) { if (++quiet >= 5) return; } else { quiet = 0; lastM = m; lastC = c; }
    }
    throw new Error('Page did not settle within ' + maxMs + 'ms');
  }
  const buttonsIn = root => node(root)._all(n => n.localName === 'button' && visible(n));
  function btn(label, root = doc.body) {
    const all = buttonsIn(root), hit = all.filter(b => norm(b.textContent) === label);
    if (!hit.length) throw new Error('No visible button "' + label + '" in ' + (node(root).id || node(root).localName) + '. Visible: ' + JSON.stringify(all.map(b => norm(b.textContent))));
    return hit[0];
  }
  async function click(x, root) {
    const n = typeof x === 'string' && root !== undefined ? btn(x, root) : node(x);
    assert.ok(visible(n), 'Clicked element is not visible: ' + (n.id || norm(n.textContent)));
    assert.ok(!n.disabled, 'Clicked element is disabled: ' + (n.id || norm(n.textContent)));
    n.click();
    await settle();
  }
  async function fill(x, value) {
    const n = node(x);
    assert.ok(visible(n), 'Filled element is not visible: ' + n.id);
    n.value = value;
    n.dispatchEvent(new Event('input'));
    n.dispatchEvent(new Event('change'));
    await settle();
  }
  async function choose(x, value) {
    const n = node(x);
    assert.ok(n.options.some(op => op.value === value && !op.disabled), 'Option ' + value + ' not available in #' + n.id);
    await fill(n, value);
    assert.equal(n.value, value);
  }
  async function attach(x, file) { const n = node(x); n.files = [file]; n.dispatchEvent(new Event('change')); await settle(); }
  async function openDetails(x) { const d = node(x); if (!d.open) await click(d.querySelector('summary')); assert.ok(d.open); }
  const sheet = () => ({open: $('sheet').open, title: txt('sheetTitle'), error: txt('sheetError'), body: txt('sheetBody')});
  const sheetClick = label => click(btn(label, 'sheetFoot'));
  const mark = () => mock.calls.length;
  const since = m => mock.calls.slice(m);
  const actionsSince = m => since(m).map(c => c.action);
  const bodies = (action, m = 0) => since(m).filter(c => c.action === action).map(c => c.body);
  const only = (action, m) => { const b = bodies(action, m); assert.equal(b.length, 1, 'Expected exactly one ' + action + ', got ' + b.length); return b[0]; };
  const P = {doc, ctx, mock, loc, sessionStorage, intervals, consoleErrors, fetchLog, $, txt, peek, visible, settle, btn, click, fill, choose, attach, openDetails, sheet, sheetClick, mark, since, actionsSince, bodies, only, ids: mock.ids};
  ALL_PAGES.push(P);
  await settle();
  return P;
}

function assertClean(P) {
  assert.deepEqual(P.mock.violations, [], 'Mock backend contract violations');
  assert.deepEqual(P.consoleErrors, [], 'Console errors');
  assert.deepEqual(P.doc._navigations, [], 'Native form submissions (missing preventDefault)');
  const walk = (v, where) => { if (v && typeof v === 'object') for (const [k, x] of Object.entries(v)) { assert.ok(!FORBIDDEN_KEYS.includes(k), 'UI sent ' + k + ' in ' + where); walk(x, where); } };
  for (const c of P.mock.calls) walk(c.body, c.action);
}

const tests = [];
const test = (name, fn) => tests.push({name, fn});

// ---------------------------------------------------------------- static
test('page structure: one inline script that parses, unique ids, required CI strings', () => {
  assert.equal(SCRIPTS.length, 1);
  assert.equal((HTML.match(/<script\b/g) || []).length, 1, 'no other <script> tags');
  new vm.Script(SCRIPT, {filename: 'inline'});
  const ids = [...HTML.matchAll(/\bid="([^"]+)"/g)].map(m => m[1]);
  assert.deepEqual(ids.filter((x, i) => ids.indexOf(x) !== i), [], 'duplicate static ids');
  for (const s of ['Meet the Avengers', 'Mission control', 'nickFuryPanel', 'nick_fury_status', 'executive_status', 'executivePanel', 'Sign in with Google']) assert.ok(HTML.includes(s), s);
  const doc = parseHTML(HTML);
  assert.deepEqual(doc._parseErrors, [], 'markup is well formed');
});

test('security: no HTML-string sinks, no third-party code, strict CSP', () => {
  assert.doesNotMatch(SCRIPT, /\.innerHTML\b|\.outerHTML\b|insertAdjacentHTML|document\.write|\beval\(|new Function\b|setTimeout\(\s*['"`]/);
  assert.doesNotMatch(HTML, /<script[^>]+src=|<link[^>]+href="https?:|<img[^>]+src="https?:|<iframe/i);
  assert.doesNotMatch(SCRIPT, /localStorage|document\.cookie|navigator\.sendBeacon|XMLHttpRequest|WebSocket/);
  const csp = (HTML.match(/http-equiv="Content-Security-Policy" content="([^"]+)"/) || [])[1];
  assert.ok(csp, 'CSP meta present');
  assert.doesNotMatch(csp, /unsafe-eval|\*;|https:\s|http:/);
  assert.match(csp, /connect-src 'self' https:\/\/\*\.auth\.ap-south-1\.amazoncognito\.com https:\/\/\*\.execute-api\.ap-south-1\.amazonaws\.com;/);
  assert.match(HTML, /<meta name="referrer" content="no-referrer">/);
  for (const k of FORBIDDEN_KEYS) assert.ok(!SCRIPT.includes(k + ':') && !SCRIPT.includes(k + '='), 'script never sets ' + k);
});

function allowlist() {
  const m = SCRIPT.match(/if\(!\[([^\]]*)\]\.includes\(action\)\)throw/);
  assert.ok(m, 'request() starts with one literal allowlist');
  const all = [...m[1].matchAll(/'([a-z0-9_]+)'/g)].map(x => x[1]);
  assert.equal(new Set(all).size, all.length, 'allowlist has no duplicates');
  return {CHAT: all.filter(a => !a.startsWith('nick_fury_')), FURY: all.filter(a => a.startsWith('nick_fury_'))};
}

function backendActions() {
  const gate = CHAT_PY.match(/if action not in \(([^)]*)\)((?: and action not in [A-Z0-9_]+)+):/);
  assert.ok(gate, 'chat.py action gate found');
  const lit = s => [...s.matchAll(/"([a-z0-9_]+)"/g)].map(m => m[1]);
  const chat = new Set(lit(gate[1]));
  for (const name of [...gate[2].matchAll(/action not in ([A-Z0-9_]+)/g)].map(m => m[1])) {
    const def = CHAT_PY.match(new RegExp('^' + name + '\\s*=\\s*[({]([^)}]*)[)}]', 'm'));
    assert.ok(def, 'chat.py defines ' + name);
    lit(def[1]).forEach(a => chat.add(a));
  }
  const start = FURY_PY.indexOf('if "requestContext" in event:'), end = FURY_PY.indexOf('if body!={"action":"nick_fury_status"}', start);
  assert.ok(start > 0 && end > start, 'manager.py HTTP dispatch found');
  const fury = new Set(lit(FURY_PY.slice(start, end + 60)).filter(a => a.startsWith('nick_fury_')));
  return {chat, fury};
}

test('allowlist: request() only knows real backend actions; literals stay inside it', async () => {
  const {chat, fury} = backendActions();
  const P = await boot({search: ''});
  const {CHAT, FURY} = allowlist(), BARE = P.peek('BARE_ACTIONS'), LOADERS = P.peek('LOADERS');
  for (const a of CHAT) assert.ok(chat.has(a), a + ' is not a chat.py action');
  for (const a of FURY) assert.ok(fury.has(a), a + ' is not a nick-fury action');
  const missingChat = [...chat].filter(a => !CHAT.includes(a)), missingFury = [...fury].filter(a => !FURY.includes(a));
  if (missingChat.length || missingFury.length) console.log('# backend actions without UI:', missingChat.concat(missingFury).join(', '));
  for (const a of BARE.concat(Object.values(LOADERS))) assert.ok(CHAT.includes(a) || FURY.includes(a), a);
  const literals = new Set([
    ...[...SCRIPT.matchAll(/request\('([a-z0-9_]+)'/g)].map(m => m[1]),
    ...[...SCRIPT.matchAll(/(?:preview|commit):(?:refresh\?)?'([a-z0-9_]+)'(?::'([a-z0-9_]+)')?/g)].flatMap(m => [m[1], m[2]]).filter(Boolean),
    ...[...SCRIPT.matchAll(/salesWrite\('([a-z0-9_]+)'/g)].map(m => m[1]),
    ...[...SCRIPT.matchAll(/'(nick_fury_[a-z_]+)'/g)].map(m => m[1]),
  ]);
  for (const a of literals) assert.ok(CHAT.includes(a) || FURY.includes(a), 'UI literal ' + a + ' is outside the allowlist');
  for (const bad of ['sales_status', 'sales_draft', 'sales_decision', 'preview', 'queue', 'cancel', 'remember', 'forget', 'nick_fury_tick', 'friday_executive_preview']) {
    const m = P.fetchLog.length;
    await assert.rejects(vm.runInContext('request(' + JSON.stringify(bad) + ',{},"tok")', P.ctx), /not available from the dashboard/);
    assert.equal(P.fetchLog.length, m, bad + ' must not reach fetch');
  }
});

// ---------------------------------------------------------------- sign-in
test('sign-in button starts PKCE with S256, state and nonce', async () => {
  const P = await boot({search: '', seed: false});
  assert.ok(P.visible(P.$('login')) && !P.visible(P.$('workspace')));
  assert.equal(P.mock.calls.length, 0);
  await P.click('googleLogin');
  assert.equal(P.loc.assigned.length, 1);
  const u = new URL(P.loc.assigned[0]), saved = JSON.parse(P.sessionStorage.getItem('friday.next.pkce'));
  assert.equal(u.origin + u.pathname, CONFIG.domain + '/oauth2/authorize');
  assert.equal(u.searchParams.get('client_id'), CONFIG.client_id);
  assert.equal(u.searchParams.get('redirect_uri'), CONFIG.redirect);
  assert.equal(u.searchParams.get('code_challenge_method'), 'S256');
  assert.equal(u.searchParams.get('identity_provider'), 'Google');
  assert.equal(u.searchParams.get('state'), saved.state);
  assert.equal(u.searchParams.get('nonce'), saved.nonce);
  assert.equal(u.searchParams.get('code_challenge'), createHash('sha256').update(saved.verifier).digest('base64url'));
});

test('sign-in rejects wrong state, wrong nonce, misconfigured redirect and OAuth errors without calling the API', async () => {
  let P = await boot({seedOverride: {state: 'other'}});
  assert.match(P.txt('error'), /browser session step/);
  assert.equal(P.mock.calls.length, 0);
  P = await boot({mock: {nonce: 'evil'}});
  assert.match(P.txt('error'), /identity check step/);
  assert.equal(P.mock.calls.length, 0);
  P = await boot({seedOverride: {at: Date.now() - 11 * 60000}});
  assert.match(P.txt('error'), /browser session step/);
  P = await boot({redirect: 'https://evil.example/friday-next/'});
  assert.match(P.txt('error'), /not configured/);
  assert.ok(P.$('googleLogin').disabled);
  P = await boot({search: '?error=access_denied'});
  assert.match(P.txt('error'), /cancelled or refused \(access_denied\)/);
  assert.equal(P.loc.search, '', 'OAuth params are stripped from the URL');
  for (const p of ALL_PAGES.slice(-5)) assert.ok(!p.visible(p.$('workspace')));
});

test('signed in: history first, then every loader once with bare bodies; OAuth code stripped', async () => {
  const P = await boot({hash: '#clients'});
  const LOADERS = P.peek('LOADERS');
  assert.equal(P.mock.calls[0].action, 'history');
  assert.deepEqual(P.mock.calls.slice(1).map(c => c.action).sort(), Object.values(LOADERS).sort());
  for (const c of P.mock.calls) assert.deepEqual(c.body, {action: c.action});
  assert.equal(P.loc.search, '');
  assert.equal(P.loc.hash, '#clients');
  assert.ok(!P.visible(P.$('login')) && P.visible(P.$('view-clients')) && !P.visible(P.$('view-today')));
  assert.equal(P.txt('status'), 'Up to date');
  assert.match(P.txt('session'), /^Session ends .* IST$/);
  assert.equal(P.intervals.length, 1);
  assert.equal(P.intervals[0].ms, 180000);
});

// ---------------------------------------------------------------- today + navigation
test('today: KPIs and ranked tasks, every task button lands in the right place', async () => {
  const P = await boot();
  assert.match(P.txt('kpis'), /Cash received ₹45,000/);
  assert.match(P.txt('kpis'), /Open deals 3 .*\+ 1 unpriced/);
  assert.match(P.txt('kpis'), /Leads to review 3/);
  const items = () => P.$('todoList').children;
  assert.equal(items().length, 8);
  assert.match(norm(items()[0].textContent), /Follow-up due.*Follow up: Re: Terraform drift/);
  assert.match(norm(items()[1].textContent), /Payment.*Has Globex · Terraform clean-up paid\?/);
  const total = Number(P.txt('badge-today'));
  assert.ok(total > 8);
  await P.click('todoMore');
  assert.equal(items().length, total);
  assert.ok(!P.visible(P.$('todoMore')));
  const go = async (label, view, check) => { await P.click(P.btn(label, 'todoList')); assert.ok(P.visible(P.$('view-' + view)), label + ' → ' + view); if (check) check(); await P.click('tab-today'); };
  await go('Record payment', 'clients', () => { assert.equal(P.$('payDeal').value, P.ids.d3); assert.equal(P.$('payCurrency').value, 'INR'); });
  await go('Review post', 'growth');
  await go('Open deal', 'clients');
  await go('See details', 'health');
  await go('Review lead', 'clients');
  await go('Retry', 'growth');
  await go('Build pack', 'growth');
  await P.click(P.btn('Review', 'todoList'));
  assert.equal(P.sheet().title, 'Approve this reply?');
  await P.sheetClick('Cancel');
  assert.ok(!P.sheet().open);
  await P.click(P.btn('Score', 'todoList'));
  assert.match(P.sheet().title, /^Score: Re: Who audits AWS spend/);
  await P.click('sheetClose');
  assert.match(P.txt('tipsList'), /Refresh and qualify candidate evidence/);
});

test('navigation: tabs, arrow keys and hash routing', async () => {
  const P = await boot();
  for (const v of ['clients', 'growth', 'assistant', 'health', 'today']) {
    await P.click('tab-' + v);
    assert.equal(P.loc.hash, '#' + v);
    assert.equal(P.$('tab-' + v).getAttribute('aria-selected'), 'true');
    for (const o of ['today', 'clients', 'growth', 'assistant', 'health']) assert.equal(P.$('view-' + o).hidden, o !== v);
  }
  P.$('tab-today').dispatchEvent(new Event('keydown', {key: 'ArrowLeft'}));
  await P.settle();
  assert.equal(P.loc.hash, '#health');
  assert.equal(P.doc.activeElement, P.$('tab-health'));
  const Q = await boot({hash: '#nonsense'});
  assert.equal(Q.loc.hash, '#today');
});

// ---------------------------------------------------------------- clients & deals
test('lead → deal: inline validation, preview, stale 409 → check again, commit', async () => {
  const P = await boot({hash: '#clients'});
  const {l1} = P.ids;
  await P.click('Turn into a deal', 'lead-' + l1);
  assert.equal(P.sheet().title, 'Turn acme-cloud.io into a deal');
  assert.equal(P.$('f-company').value, 'Acme Cloud');
  await P.fill('f-company', '  ');
  let m = P.mark();
  await P.sheetClick('Check');
  assert.equal(P.txt('f-company-err'), 'Enter the company name.');
  assert.equal(P.$('f-company').getAttribute('aria-invalid'), 'true');
  assert.deepEqual(P.since(m), []);
  await P.fill('f-company', 'Acme Cloud Ltd');
  await P.choose('f-currency', 'USD');
  await P.sheetClick('Check');
  const payload = {lead_id: l1, company_name: 'Acme Cloud Ltd', deal_name: 'AWS cost assessment — Acme Cloud', currency: 'USD'};
  assert.deepEqual(P.only('r5_lead_promote_preview', m), {action: 'r5_lead_promote_preview', ...payload});
  assert.equal(P.sheet().title, 'Create this deal?');
  assert.match(P.sheet().body, /Acme Cloud Ltd \(already in CRM\)/);
  P.mock.state.forceStale.add('r5_lead_promote_commit');
  await P.sheetClick('Create deal');
  assert.match(P.sheet().body, /Something changed since you checked/);
  m = P.mark();
  await P.sheetClick('Check again');
  assert.deepEqual(P.actionsSince(m), ['r5_lead_promote_preview']);
  await P.sheetClick('Create deal');
  const c = P.only('r5_lead_promote_commit', m);
  assert.deepEqual(Object.keys(c).sort(), ['action', 'confirm', 'currency', 'company_name', 'deal_name', 'digest', 'lead_id', 'revision'].sort());
  assert.equal(c.confirm, true);
  assert.equal(c.revision, 7);
  assert.match(c.digest, HEX64);
  assert.ok(!P.sheet().open);
  assert.match(P.txt('toasts'), /Deal created for Acme Cloud Ltd\./);
  assert.deepEqual(P.actionsSince(m).slice(2).sort(), ['native_crm_list', 'native_crm_status', 'r5_analytics_view', 'r5_business_view', 'r5_thor_view']);
});

test('deals: move stage, proposal preview with validation and edit, add a deal', async () => {
  const P = await boot({hash: '#clients'});
  const {d1, d2, c1} = P.ids;
  await P.click('Move forward', 'deal-' + d1);
  await P.fill('f-note', 'too short');
  let m = P.mark();
  await P.sheetClick('Save');
  assert.match(P.txt('f-note-err'), /at least 12 characters/);
  assert.deepEqual(P.since(m), []);
  await P.fill('f-note', 'Call on 9 Dec — they want a proposal by Friday');
  await P.sheetClick('Save');
  assert.deepEqual(P.only('native_crm_deal_stage', m), {action: 'native_crm_deal_stage', revision: 7, confirm: true, id: d1, stage: 'DISCOVERY', note: 'Call on 9 Dec — they want a proposal by Friday'});
  assert.ok(!P.sheet().open);
  assert.match(P.txt('toasts'), /moved to Discovery call/);

  await P.click('Preview a proposal', 'deal-' + d2);
  assert.equal(P.$('f-price').value, '4000');
  await P.fill('f-price', 'four thousand');
  m = P.mark();
  await P.sheetClick('Preview proposal');
  assert.match(P.txt('f-scope-err'), /Describe the work/);
  assert.match(P.txt('f-price-err'), /Enter a price above 0/);
  assert.deepEqual(P.since(m), []);
  await P.fill('f-scope', 'AWS cost review of 3 accounts');
  await P.fill('f-deliv', 'Written report and a 1-hour walkthrough call');
  await P.fill('f-price', '4,000');
  await P.fill('f-cost', '1500');
  await P.sheetClick('Preview proposal');
  assert.deepEqual(P.only('r5_proposal_preview', m), {action: 'r5_proposal_preview', deal_id: d2, scope: 'AWS cost review of 3 accounts', deliverables: 'Written report and a 1-hour walkthrough call', price: '4000', delivery_cost: '1500', min_margin_pct: '30', currency: 'USD'});
  assert.equal(P.sheet().title, 'Proposal preview');
  assert.match(P.sheet().body, /Profit target met.*62\.50% \(target 30%\)/);
  await P.sheetClick('Edit');
  assert.equal(P.$('f-scope').value, 'AWS cost review of 3 accounts');
  await P.sheetClick('Cancel');

  await P.click('newDeal');
  await P.fill('f-name', 'Acme · Kubernetes retainer');
  await P.fill('f-amount', 'lots');
  await P.fill('f-campaign', 'Bad Tag');
  m = P.mark();
  await P.sheetClick('Add deal');
  assert.match(P.txt('f-amount-err'), /Numbers only/);
  assert.match(P.txt('f-campaign-err'), /Lowercase/);
  assert.deepEqual(P.since(m), []);
  await P.fill('f-amount', '2,50,000');
  await P.fill('f-campaign', '');
  await P.sheetClick('Add deal');
  assert.deepEqual(P.only('native_crm_deal_create', m), {action: 'native_crm_deal_create', revision: 8, confirm: true, company_id: c1, name: 'Acme · Kubernetes retainer', currency: 'INR', amount: '250000', campaign: ''});
  assert.match(P.txt('toasts'), /Deal added\./);
  assert.match(P.txt('dealsList'), /Acme · Kubernetes retainer/);
});

test('payment: validation, file fingerprint, preview, commit, duplicate notice', async () => {
  const P = await boot({hash: '#clients'});
  const {d3} = P.ids;
  await P.click('Record a payment', 'deal-' + d3);
  assert.equal(P.$('payDeal').value, d3);
  let m = P.mark();
  await P.click('paySubmit');
  assert.equal(P.txt('payStatus'), 'Please fix the highlighted fields.');
  assert.match(P.txt('payRef-err'), /invoice or bank reference/);
  assert.match(P.txt('payAmount-err'), /Enter the amount/);
  assert.match(P.txt('payProof-err'), /Attach proof/);
  await P.fill('payRef', 'INV-2001');
  await P.fill('payAmount', '45,000.50');
  await P.fill('payWhen', localInput(Date.now() + 3 * 3600000));
  await P.attach('payProof', new FakeFile('receipt.pdf', 'bank receipt 2001'));
  await P.click('paySubmit');
  assert.match(P.txt('payWhen-err'), /not in the future/);
  assert.deepEqual(P.since(m), []);
  const when = localInput(Date.now() - 2 * 3600000);
  await P.fill('payWhen', when);
  await P.click('paySubmit');
  const payload = {receipt_id: 'INV-2001', deal_id: d3, amount: '45000.50', currency: 'INR', received_at: withOffset(when), evidence_sha256: sha256('bank receipt 2001')};
  assert.deepEqual(P.only('r5_receipt_preview', m), {action: 'r5_receipt_preview', ...payload});
  assert.equal(P.sheet().title, 'Save this payment?');
  assert.match(P.sheet().body, /Cash after saving ₹90,000\.50/);
  await P.sheetClick('Save payment');
  const c = P.only('r5_receipt_commit', m);
  assert.deepEqual({...c, digest: 'x'}, {action: 'r5_receipt_commit', ...payload, revision: 2, digest: 'x', confirm: true});
  assert.ok(!P.sheet().open);
  assert.equal(P.$('payRef').value, '');
  assert.match(P.txt('toasts'), /Payment saved/);
  assert.ok(P.actionsSince(m).includes('r5_business_view') && P.actionsSince(m).includes('r5_growth_view'));

  await P.choose('payDeal', d3);
  await P.fill('payRef', 'INV-2001');
  await P.fill('payAmount', '45000.50');
  await P.fill('payWhen', when);
  await P.openDetails('payHashBox');
  await P.fill('payHash', 'abc123');
  P.$('payHashBox').open = false;
  m = P.mark();
  await P.click('paySubmit');
  assert.ok(P.$('payHashBox').open, 'fingerprint section opens to show its error');
  assert.match(P.txt('payHash-err'), /64 characters/);
  assert.match(P.txt('payProof-err'), /Fix the fingerprint below/);
  assert.deepEqual(P.since(m), []);
  await P.fill('payHash', sha256('bank receipt 2001').toUpperCase());
  await P.click('paySubmit');
  assert.equal(P.only('r5_receipt_preview', m).evidence_sha256, sha256('bank receipt 2001'));
  assert.match(P.sheet().body, /already recorded with these exact details/);
  await P.sheetClick('Cancel');
});

test('conversations: approve, authorize, score (with stale 409), track, follow-up, link, archive, stop', async () => {
  const P = await boot({hash: '#clients'});
  const {s1, s2, s3, s4} = P.ids;
  const rev = () => P.peek('data.sales.revision');
  let m = P.mark(), r = rev();
  await P.click('Review & decide', 'sale-' + s1);
  await P.sheetClick('Approve');
  assert.deepEqual(P.only('sales_decide', m), {action: 'sales_decide', revision: r, id: s1, decision: 'APPROVE', confirm: true});
  assert.match(P.txt('toasts'), /Draft approved\. Nothing was sent\./);

  m = P.mark(); r = rev();
  await P.click('Allow this email to be sent', 'sale-' + s4);
  await P.sheetClick('Allow sending');
  assert.equal(P.sheet().error, 'Tick the box above to confirm.');
  assert.deepEqual(P.since(m), []);
  await P.click('sheetCheck');
  await P.sheetClick('Allow sending');
  assert.deepEqual(P.only('sales_authorize_send', m), {action: 'sales_authorize_send', revision: r, id: s4, confirm: true});
  assert.match(P.txt('sale-' + s4), /You allowed this email/);

  vm.runInContext('data.sales.revision=1', P.ctx);
  await P.click('Score prospect', 'sale-' + s3);
  for (const k of ['buying_intent', 'service_fit', 'decision_maker', 'company_verified']) await P.choose('f-' + k, 'yes');
  await P.choose('f-commercial_potential', 'no');
  assert.match(P.sheet().body, /Score: 75\/100 Can be marked Qualified/);
  await P.fill('f-note', 'CTO said budget is approved for Q1');
  m = P.mark();
  await P.sheetClick('Save score');
  assert.match(P.sheet().error, /This list changed since you opened it/);
  assert.deepEqual(P.actionsSince(m), ['sales_score', 'sales_read']);
  m = P.mark(); r = rev();
  await P.sheetClick('Save score');
  assert.deepEqual(P.only('sales_score', m), {action: 'sales_score', revision: r, id: s3, note: 'CTO said budget is approved for Q1', confirm: true, factors: {buying_intent: true, service_fit: true, decision_maker: true, urgency: null, commercial_potential: false, company_verified: true}});

  m = P.mark(); r = rev();
  await P.click('Update progress', 'sale-' + s3);
  await P.choose('f-stage', 'QUALIFIED');
  assert.equal(P.$('f-date').value, addDays(3));
  await P.fill('f-note', 'Scored 75 and confirmed fit on the thread');
  await P.sheetClick('Save');
  assert.deepEqual(P.only('sales_track', m), {action: 'sales_track', revision: r, id: s3, stage: 'QUALIFIED', note: 'Scored 75 and confirmed fit on the thread', follow_up: addDays(3), confirm: true});

  m = P.mark(); r = rev();
  await P.click('Change follow-up date', 'sale-' + s2);
  await P.fill('f-date', addDays(40));
  await P.fill('f-note', 'They asked to talk next week');
  await P.sheetClick('Save');
  assert.match(P.txt('f-date-err'), /next 30 days/);
  await P.fill('f-date', addDays(10));
  await P.sheetClick('Save');
  assert.deepEqual(P.only('sales_followup', m), {action: 'sales_followup', revision: r, id: s2, note: 'They asked to talk next week', confirm: true, follow_up: addDays(10)});

  m = P.mark(); r = rev();
  await P.click('Link CRM record', 'sale-' + s2);
  await P.fill('f-contact', 'abc');
  await P.fill('f-note', 'Matches HubSpot contact for Globex CTO');
  await P.sheetClick('Save link');
  assert.match(P.txt('f-contact-err'), /numbers only/);
  await P.fill('f-contact', '12345');
  await P.sheetClick('Save link');
  assert.deepEqual(P.only('sales_crm_link', m), {action: 'sales_crm_link', revision: r, id: s2, note: 'Matches HubSpot contact for Globex CTO', confirm: true, contact_id: '12345', deal_id: ''});

  m = P.mark(); r = rev();
  await P.click('Update progress', 'sale-' + s2);
  await P.choose('f-stage', 'LOST');
  assert.ok(!P.visible(P.$('f-date')), 'no date for a closed stage');
  await P.fill('f-note', 'They chose an in-house team instead');
  await P.sheetClick('Save');
  assert.deepEqual(P.only('sales_track', m), {action: 'sales_track', revision: r, id: s2, stage: 'LOST', note: 'They chose an in-house team instead', follow_up: '', confirm: true});

  m = P.mark(); r = rev();
  await P.click('Archive', 'sale-' + s2);
  await P.sheetClick('Archive');
  assert.deepEqual(P.only('sales_archive', m), {action: 'sales_archive', revision: r, id: s2, confirm: true});
  assert.throws(() => P.$('sale-' + s2));

  m = P.mark(); r = rev();
  await P.click('Stop contact', 'sale-' + s3);
  await P.choose('f-reason', 'NOT_INTERESTED');
  await P.fill('f-note', 'Replied that they are not interested');
  await P.sheetClick('Stop contact');
  assert.deepEqual(P.only('sales_stop', m), {action: 'sales_stop', revision: r, id: s3, note: 'Replied that they are not interested', confirm: true, reason: 'NOT_INTERESTED'});
  assert.match(P.txt('sale-' + s3), /Stopped: Not interested/);
});

test('reply drafts: public link and email source rules, exact sales_create payloads', async () => {
  const P = await boot({hash: '#clients'});
  await P.openDetails('draftDetails');
  await P.fill('draftSource', 'https://evil.example/item?id=1');
  await P.fill('draftSubject', 'Re: EKS help');
  await P.fill('draftBody', 'Hi, happy to help with your EKS bill.');
  let m = P.mark();
  await P.click('draftSave');
  assert.match(P.txt('draftSource-err'), /Hacker News item or LinkedIn post/);
  assert.deepEqual(P.since(m), []);
  await P.fill('draftSource', 'https://news.ycombinator.com/item?id=41239999');
  let r = P.peek('data.sales.revision');
  await P.click('draftSave');
  assert.deepEqual(P.only('sales_create', m), {action: 'sales_create', revision: r, payload: {source: 'https://news.ycombinator.com/item?id=41239999', channel: 'PUBLIC_RESPONSE', recipient: '', subject: 'Re: EKS help', body: 'Hi, happy to help with your EKS bill.'}});
  assert.ok(!P.$('draftDetails').open);
  assert.equal(P.$('draftSubject').value, '');

  await P.openDetails('draftDetails');
  await P.choose('draftChannel', 'EMAIL_DRAFT');
  assert.ok(!P.visible(P.$('draftSource')) && P.visible(P.$('draftRecipient')));
  await P.fill('draftRecipient', 'me@launchlayer.in');
  await P.fill('draftSubject', 'Your AWS review');
  await P.fill('draftBody', 'Hi, here is the outline we discussed.');
  m = P.mark();
  await P.click('draftSave');
  assert.match(P.txt('draftRecipient-err'), /not a launchlayer\.in address/);
  await P.fill('draftRecipient', 'Ops@Client.io');
  r = P.peek('data.sales.revision');
  await P.click('draftSave');
  assert.deepEqual(P.only('sales_create', m), {action: 'sales_create', revision: r, payload: {source: 'nativecrm:contact:' + sha256('contact:ops@client.io'), channel: 'EMAIL_DRAFT', recipient: 'ops@client.io', subject: 'Your AWS review', body: 'Hi, here is the outline we discussed.'}});
  assert.match(P.txt('salesList'), /Your AWS review/);
});

test('imports: CRM file and lead files (add and refresh) through preview and commit', async () => {
  const P = await boot({hash: '#clients'});
  await P.openDetails('crmImport');
  await P.attach('crmFile', new FakeFile('crm.json', '{not json'));
  let m = P.mark();
  await P.click('crmPreview');
  assert.match(P.txt('crmFile-err'), /not valid JSON/);
  assert.deepEqual(P.since(m), []);
  const manifest = {source: 'OWNER_REVIEWED', companies: [{source_id: '101', domain: 'initech.com', name: 'Initech'}], contacts: [], deals: [], activities: []};
  await P.attach('crmFile', new FakeFile('crm.json', JSON.stringify(manifest)));
  await P.click('crmPreview');
  assert.deepEqual(P.only('native_crm_import_preview', m), {action: 'native_crm_import_preview', manifest});
  assert.match(P.sheet().body, /Companies 3 after import \(\+1\)/);
  await P.sheetClick('Import');
  const c = P.only('native_crm_import_commit', m);
  assert.deepEqual({...c, digest: 'x'}, {action: 'native_crm_import_commit', manifest, revision: 7, digest: 'x', confirm: true});
  assert.match(P.txt('toasts'), /CRM records imported/);

  await P.openDetails('leadsImport');
  const leads = [{domain: 'initech.com', source_url: 'https://news.ycombinator.com/item?id=1'}];
  await P.attach('leadFile', new FakeFile('leads.json', JSON.stringify(leads)));
  P.mock.state.forceStale.add('r5_leads_commit');
  m = P.mark();
  await P.click('leadPreview');
  assert.deepEqual(P.only('r5_leads_preview', m), {action: 'r5_leads_preview', leads});
  await P.sheetClick('Add leads');
  await P.sheetClick('Check again');
  await P.sheetClick('Add leads');
  assert.equal(P.bodies('r5_leads_commit', m).length, 2);
  assert.match(P.txt('toasts'), /Leads saved \(4 total\)/);

  await P.openDetails('leadsImport');
  await P.attach('leadFile', new FakeFile('leads.json', JSON.stringify({state: 'PREVIEW', permission_inferred: false, leads})));
  await P.choose('leadMode', 'refresh');
  m = P.mark();
  await P.click('leadPreview');
  assert.deepEqual(P.only('r5_refresh_preview', m), {action: 'r5_refresh_preview', leads});
  await P.sheetClick('Update leads');
  assert.equal(P.only('r5_refresh_commit', m).revision, 4);
});

// ---------------------------------------------------------------- growth
test('growth: monetization bars and channel numbers preview → commit (with stale 409)', async () => {
  const P = await boot({hash: '#growth'});
  assert.match(P.txt('monetization'), /YouTube.*Subscribers 312 of 500 · 62\.4%/);
  assert.match(P.txt('monetization'), /Instagram.*Saves \+ shares rate \(goal 3%\)/);
  assert.match(P.txt('reserve'), /LinkedIn 2 approved YouTube 1 approved Instagram 0 approved/);
  await P.choose('snapChannel', 'YouTube');
  await P.fill('snap-stayed_to_watch_pct', '101');
  let m = P.mark();
  await P.click('snapSubmit');
  assert.match(P.txt('snap-stayed_to_watch_pct-err'), /between 0 and 100/);
  assert.deepEqual(P.since(m), []);
  await P.choose('snapChannel', 'Instagram');
  assert.equal(P.$('snap-subscribers_or_followers').value, '1830');
  await P.fill('snap-reach', '30,000');
  await P.click('stream-affiliate');
  const when = localInput(Date.now() - 3600000);
  await P.fill('snapWhen', when);
  await P.click('snapSubmit');
  const payload = {channel: 'Instagram', observed_at: withOffset(when), subscribers_or_followers: 1830, reach: 30000, saves: 410, shares: 380, qualified_inquiries: 2, monetized_streams: ['affiliate']};
  assert.deepEqual(P.only('r5_growth_snapshot_preview', m), {action: 'r5_growth_snapshot_preview', ...payload});
  assert.match(P.sheet().body, /Your progress after saving/);
  P.mock.state.forceStale.add('r5_growth_snapshot_commit');
  await P.sheetClick('Save numbers');
  await P.sheetClick('Check again');
  await P.sheetClick('Save numbers');
  const commits = P.bodies('r5_growth_snapshot_commit', m);
  assert.equal(commits.length, 2);
  assert.deepEqual({...commits[1], digest: 'x'}, {action: 'r5_growth_snapshot_commit', ...payload, revision: 5, digest: 'x', confirm: true});
  assert.match(P.txt('toasts'), /Instagram numbers saved/);
  assert.ok(P.actionsSince(m).includes('r5_analytics_view'), 'saved numbers refresh the live view');
  assert.equal(P.$('snap-reach').value, '30000');
});

test('growth: live numbers render; refresh sends an exact bare body and explains the rate limit', async () => {
  const P = await boot({hash: '#growth'});
  assert.match(P.txt('analyticsKpis'), /Cash received \(30d, INR\) ₹45,000 \+45,000 in 7 days/);
  assert.match(P.txt('analyticsKpis'), /Total followers 3,082 -4 in 7 days/);
  assert.match(P.txt('analyticsKpis'), /Emails sent \(7d\) — Not connected/);
  assert.match(P.txt('analyticsFunnel'), /Offer-page clicks \(30d\) — .*Deals won \(30d\) 1 50% of the step before/);
  assert.match(P.txt('analyticsFunnel'), /Views \(28d\) 41,200 Offer-page/, 'a ratio above 100% is not shown as a conversion');
  assert.match(P.txt('analyticsState'), /^Live data collected 3 h ago\.$/);
  await P.openDetails('analyticsMore');
  const detail = P.txt('analyticsMore');
  assert.match(detail, /YouTube Live .*Subscribers 312 .*Posted by the queue \(30 days\) 4 Scheduled 2/);
  assert.match(detail, /Instagram Manual snapshot .*Followers 1,830/);
  assert.match(detail, /LinkedIn Not connected No numbers yet Add the LinkedIn token/);
  assert.match(detail, /Payments Live .*Total received/);
  assert.match(detail, /Email Error FRIDAY will retry/);
  assert.match(detail, /Data sources .*Email · updated 30 min ago · Gmail API 503/);
  assert.match(detail, /Earning milestones YouTube Building Fan funding · 500 subscribers 62\.4%/);
  let m = P.mark();
  await P.click('analyticsRefresh');
  assert.deepEqual(P.actionsSince(m), ['r5_analytics_refresh']);
  assert.deepEqual(P.only('r5_analytics_refresh', m), {action: 'r5_analytics_refresh'});
  assert.match(P.txt('toasts'), /Live numbers refreshed\./);
  assert.match(P.txt('analyticsState'), /Live data collected 1 min ago\. Next live refresh possible after/);
  m = P.mark();
  await P.click('analyticsRefresh');
  assert.match(P.txt('toasts'), /refreshed recently\. You can refresh again in 25 min/);
  assert.equal(P.$('analyticsRefresh').disabled, false);
  assert.equal(P.$('analyticsRefresh').textContent, 'Refresh live data');
});

test('growth: 10X content pack form with live 18/20 gate and exact payload', async () => {
  const P = await boot({hash: '#growth'});
  assert.ok(P.$('packSubmit').disabled, 'gate closed until a hook scores 18');
  await P.fill('packTopic', 'NAT gateway bill shock');
  await P.choose('packOffer', 'r5-partner-pilot');
  await P.fill('packSymptom', 'Your AWS bill jumped with no new traffic');
  await P.fill('packProof', 'Lab: 2 TB through NAT cost $90; gateway endpoint cost $0');
  await P.fill('packKeyword', 'nat gw!');
  assert.equal(P.$('packKeyword').value, 'NATGW');
  const scores = {specificity: 4, curiosity: 4, visible_proof: 4, truthfulness: 3, audience_fit: 3};
  for (const [k, v] of Object.entries(scores)) await P.choose('hook-0-' + k, String(v));
  assert.equal(P.txt('hook-0-total'), '18 / 20');
  assert.ok(!P.$('packSubmit').disabled);
  assert.match(P.txt('packGate'), /Best hook: 18 \/ 20 Ready — hook 1 will be used/);
  const texts = ['Your NAT gateway is quietly billing you $90 a month', 'The AWS line item nobody reads', 'I moved 2 TB and paid nothing', 'Stop paying AWS for S3 traffic', ''];
  for (let i = 0; i < 5; i++) await P.fill('hook-' + i + '-text', texts[i]);
  let m = P.mark();
  await P.click('packSubmit');
  assert.match(P.txt('hook-4-text-err'), /Write hook 5/);
  assert.deepEqual(P.since(m), []);
  texts[4] = 'One checkbox cut our bill by 30%';
  await P.fill('hook-4-text', texts[4]);
  await P.click('packSubmit');
  assert.match(P.txt('packProof-err'), /Remove the money amount\. Drafts cannot include links/);
  assert.match(P.txt('hook-0-text-err'), /Remove the money amount/);
  assert.match(P.txt('hook-4-text-err'), /Remove the percentage/);
  assert.deepEqual(P.since(m), [], 'text FRIDAY would refuse is caught before sending');
  texts[0] = 'Your NAT gateway is quietly doubling your AWS bill';
  texts[4] = 'One checkbox cut our bill in half';
  await P.fill('packProof', 'Lab: 2 TB through NAT was billed; the gateway endpoint was free');
  await P.fill('hook-0-text', texts[0]);
  await P.fill('hook-4-text', texts[4]);
  await P.click('packSubmit');
  const zero = {specificity: 0, curiosity: 0, visible_proof: 0, truthfulness: 0, audience_fit: 0};
  assert.deepEqual(P.only('r5_content_pack_create', m), {action: 'r5_content_pack_create', topic: 'NAT gateway bill shock', symptom: 'Your AWS bill jumped with no new traffic', lab_proof: 'Lab: 2 TB through NAT was billed; the gateway endpoint was free', offer_tag: 'r5-partner-pilot', dm_keyword: 'NATGW', hooks: texts.map((text, i) => ({text, scores: i ? zero : scores}))});
  assert.match(P.txt('packResult'), /Pack built: 8 pieces from one idea/);
  assert.match(P.txt('packsList'), /NAT gateway bill shock · hook 18\/20 · 8 pieces/);
});

test('growth: approve text and video assets with the right review fields', async () => {
  const P = await boot({hash: '#growth'});
  await P.fill('assetHash', 'not-a-hash');
  let m = P.mark();
  await P.click('assetSubmit');
  assert.match(P.txt('assetHash-err'), /64-character fingerprint/);
  const fp = sha256('final linkedin text');
  await P.fill('assetHash', fp);
  await P.click('assetSubmit');
  assert.match(P.txt('assetChecks-err'), /Tick every confirmation/);
  assert.deepEqual(P.since(m), []);
  for (const id of ['assetRights', 'assetTech', 'assetOwner']) await P.click(id);
  await P.click('assetSubmit');
  assert.equal(P.sheet().title, 'Add to your reserve?');
  await P.sheetClick('Approve');
  assert.deepEqual(P.only('r5_asset_approve_commit', m), {action: 'r5_asset_approve_commit', fingerprint: fp, channel: 'LinkedIn', kind: 'text', rights_clear: true, technical_review: fp, owner_approval: fp});
  assert.match(P.txt('toasts'), /Approved\. LinkedIn now has 3 ready\./);
  assert.equal(P.$('assetHash').value, '');

  await P.attach('assetFile', new FakeFile('final.mp4', 'video bytes'));
  assert.equal(P.$('assetHash').value, sha256('video bytes'));
  await P.choose('assetChannel', 'YouTube');
  assert.equal(P.$('assetKind').value, 'video');
  assert.ok(P.$('assetKind').options[0].disabled, 'text posts are LinkedIn-only');
  assert.ok(P.visible(P.$('assetThorScore')));
  await P.fill('assetThorScore', '90');
  for (const id of ['assetRights', 'assetTech', 'assetOwner', 'assetThorFinal']) await P.click(id);
  m = P.mark();
  await P.click('assetSubmit');
  assert.match(P.txt('assetThorScore-err'), /95–100/);
  await P.fill('assetThorScore', '97');
  await P.click('assetSubmit');
  assert.match(P.txt('assetChecks-err'), /opening must score 18/);
  for (const k of ['specificity', 'curiosity', 'visible_proof', 'truthfulness', 'audience_fit']) await P.choose('asset-open-' + k, '4');
  assert.match(P.txt('assetOpenTotal'), /20 \/ 20 — passes/);
  await P.click('assetSubmit');
  await P.sheetClick('Approve');
  const v = sha256('video bytes');
  assert.deepEqual(P.only('r5_asset_approve_commit', m), {action: 'r5_asset_approve_commit', fingerprint: v, channel: 'YouTube', kind: 'video', rights_clear: true, technical_review: v, owner_approval: v, thor_final_review: v, thor_score: 97, thor_opening_scores: {specificity: 4, curiosity: 4, visible_proof: 4, truthfulness: 4, audience_fit: 4}});
});

test('growth: today’s drafts — approve, publish, revision and recovery go to nick-fury with exact bodies', async () => {
  const P = await boot({hash: '#growth'});
  const {fp, review, fail} = P.ids, day = P.mock.today;
  let m = P.mark();
  await P.click('Approve the LinkedIn text', 'draftsTodayActions');
  await P.sheetClick('Approve text');
  assert.equal(P.sheet().error, 'Tick the box above to confirm.');
  await P.click('sheetCheck');
  await P.sheetClick('Approve text');
  assert.deepEqual(P.only('nick_fury_approve_channel', m), {action: 'nick_fury_approve_channel', day, channel: 'LinkedIn', fingerprint: fp, confirm: true});
  assert.equal(P.since(m)[0].endpoint, 'nick-fury');
  m = P.mark();
  await P.click('Publish to LinkedIn now', 'draftsTodayActions');
  assert.match(P.sheet().body, /submits the exact approved text/);
  await P.click('sheetCheck');
  await P.sheetClick('Publish now');
  assert.deepEqual(P.only('nick_fury_publish_channel', m), {action: 'nick_fury_publish_channel', day, channel: 'LinkedIn', fingerprint: fp, confirm: true});
  m = P.mark();
  await P.click('Request a revised draft', 'draftsTodayActions');
  await P.click('sheetCheck');
  await P.sheetClick('Request revision');
  assert.deepEqual(P.only('nick_fury_editorial_revision', m), {action: 'nick_fury_editorial_revision', day, review_sha256: review, confirm_free_tier: true});
  m = P.mark();
  await P.click('Retry once', 'draftsTodayActions');
  await P.click('sheetCheck');
  await P.sheetClick('Retry once');
  assert.deepEqual(P.only('nick_fury_recover_content', m), {action: 'nick_fury_recover_content', day, failure_sha256: fail, confirm_free_tier: true});
  assert.match(P.txt('toasts'), /Retry submitted/);
});

test('growth: local media previews and post performance switcher', async () => {
  const P = await boot({hash: '#growth'});
  const [li, yt] = P.$('draftsTodayList').children;
  await P.openDetails(li);
  await P.click('Render private carousel', li);
  assert.match(norm(li.textContent), /PNG previews made on this device/);
  await P.click('Download PNG 1', li);
  await P.settle();
  assert.equal(P.doc._clicks.length, 1);
  assert.match(P.doc._clicks[0].download, /^launchlayer-\d{4}-\d{2}-\d{2}-linkedin-1-preview\.png$/);
  await P.openDetails(yt);
  await P.click('Render private scene cards', yt);
  await P.click('Make a silent 24-second video preview', yt);
  assert.match(norm(yt.textContent), /Video previews are not supported in this browser/);
  assert.equal(P.$('postCh-LinkedIn').getAttribute('aria-pressed'), 'true');
  await P.click('postCh-Instagram');
  assert.equal(P.$('postCh-Instagram').getAttribute('aria-pressed'), 'true');
  assert.match(P.txt('postReport'), /3 signs your AWS bill is leaking.*Saves 96/);
});

// ---------------------------------------------------------------- health
test('health: refresh panels, provider probes, prepare reply / bid review, team shortcuts', async () => {
  const P = await boot({hash: '#health'});
  assert.match(P.txt('executiveSummary'), /Assignments accepted today 5 of 8/);
  assert.match(P.txt('nickFuryTasks'), /Today’s goal: Turn NAT-gateway cost pain/);
  assert.match(P.txt('thorReport'), /Fresh leads 2/);
  assert.match(P.txt('runtimeReport'), /08:00 IST/);
  assert.match(P.txt('opsReport'), /Manager MANAGED/);
  let m = P.mark();
  await P.click('executiveRefresh');
  await P.click('nickFuryRefresh');
  assert.deepEqual(P.actionsSince(m), ['executive_status', 'nick_fury_status', 'spiderman_status']);
  m = P.mark();
  await P.click('commercialProbe');
  await P.click('contentProbe');
  assert.deepEqual(P.bodies('nick_fury_provider_probe', m), [{action: 'nick_fury_provider_probe', group: 'commercial'}, {action: 'nick_fury_provider_probe', group: 'content'}]);
  assert.match(P.txt('providerCheckResults'), /Gemini OK/);
  const buyers = P.$('nickFuryTasks')._all(n => n.localName === 'details' && /^Black Widow · people asking for help/.test(norm(n.firstChild.textContent)))[0];
  await P.openDetails(buyers);
  await P.click('Prepare a reply', buyers);
  assert.ok(P.visible(P.$('view-clients')) && P.$('draftDetails').open);
  assert.equal(P.$('draftChannel').value, 'PUBLIC_RESPONSE');
  assert.equal(P.$('draftSource').value, 'https://news.ycombinator.com/item?id=41239999');
  assert.equal(P.$('draftSubject').value, 'Re: Kubernetes cost optimisation');
  await P.click('tab-health');
  await P.openDetails(buyers);
  await P.click('Prepare bid review', buyers);
  assert.equal(P.$('draftChannel').value, 'TENDER_REVIEW');
  assert.equal(P.$('draftSource').value, 'https://www.find-tender.service.gov.uk/Notice/054321-2026');
  await P.click('tab-health');
  await P.click('ask-vision');
  assert.ok(P.visible(P.$('view-assistant')));
  assert.equal(P.$('message').value, 'What is Vision working on today, and does anything need my attention?');
});

// ---------------------------------------------------------------- assistant
test('assistant: send, quick prompt, Enter key, 409 reload, clear with confirmation', async () => {
  const P = await boot({hash: '#assistant'});
  assert.match(P.txt('dialogue'), /You Daily briefing FRIDAY Daily workflow/);
  let m = P.mark();
  await P.fill('message', '  Which deal is closest to paying?  ');
  await P.click('send');
  assert.deepEqual(P.only('ask', m), {action: 'ask', message: 'Which deal is closest to paying?', revision: 4});
  assert.equal(P.$('message').value, '');
  assert.match(P.txt('dialogue'), /2 open deals, 3 leads waiting/);
  m = P.mark();
  await P.click('qp-sales');
  assert.deepEqual(P.only('ask', m), {action: 'ask', message: 'What are my sales figures?', revision: 5});
  m = P.mark();
  await P.fill('message', 'What is blocked?');
  P.$('message').dispatchEvent(new Event('keydown', {key: 'Enter'}));
  await P.settle();
  assert.equal(P.only('ask', m).revision, 6);
  vm.runInContext('chatRevision=1', P.ctx);
  m = P.mark();
  await P.fill('message', 'Hello again');
  await P.click('send');
  assert.deepEqual(P.actionsSince(m), ['ask', 'history']);
  assert.match(P.txt('feedback'), /changed in another tab/);
  await P.fill('message', '');
  m = P.mark();
  await P.click('clearChat');
  assert.equal(P.sheet().title, 'Clear the conversation?');
  await P.sheetClick('Clear');
  assert.deepEqual(P.only('clear', m), {action: 'clear', confirm: true});
  assert.match(P.txt('dialogue'), /No messages yet/);
  await P.click('clearChat');
  assert.ok(!P.sheet().open, 'nothing to clear');
  assert.ok(P.$('mic').disabled && P.$('hands').disabled, 'voice disabled without browser support');
});

// ---------------------------------------------------------------- states, errors, session
test('pepper: an approval reaches Pepper, the budget check and slot hold send exact nick-fury bodies', async () => {
  const P = await boot({hash: '#growth'});
  const fp = sha256('pepper linkedin text');
  await P.fill('assetHash', fp);
  for (const id of ['assetRights', 'assetTech', 'assetOwner']) await P.click(id);
  let m = P.mark();
  await P.click('assetSubmit');
  await P.sheetClick('Approve');
  const writes = P.since(m).filter(c => !['r5_growth_view', 'nick_fury_status'].includes(c.action));
  assert.deepEqual(writes.map(c => c.endpoint + ':' + c.action), ['chat:r5_asset_approve_commit', 'nick-fury:nick_fury_sync_approved_assets']);
  const sync = writes[1].body;
  assert.deepEqual(Object.keys(sync).sort(), ['action', 'assets', 'confirm']);
  assert.equal(sync.confirm, true);
  assert.equal(sync.assets.length, 4, 'the whole ledger chat.py returned, not just the new asset');
  const mine = sync.assets.find(a => a.fingerprint === fp);
  assert.deepEqual(mine, {fingerprint: fp, channel: 'LinkedIn', kind: 'text', rights_clear: true, technical_review: fp, owner_approval: fp, approved_at: mine.approved_at});
  const video = sync.assets.find(a => a.kind === 'video');
  assert.deepEqual(Object.keys(video.thor_opening_review).sort(), ['critical_defects', 'fingerprint', 'reviewer', 'scores', 'stage']);
  assert.match(P.txt('toasts'), /Pepper now sees 4 approved assets/);

  await P.click('tab-health');
  assert.match(P.txt('pepperReserve'), /Approved assets In sync · 4 approved/);
  assert.match(P.txt('pepper-LinkedIn'), /On hold.*Why: budget unverified/);
  assert.match(P.txt('pepper-Instagram'), /On hold.*connection unavailable.*Reconnect this channel/);
  assert.match(P.txt('pepper-YouTube'), /Needs checking.*inventory unknown/);
  assert.throws(() => P.btn('Hold next slot', 'pepperReserve'), /No visible button/);

  await P.click('Record today’s budget check', 'pepperReserve');
  await P.fill('f-bnote', '');
  await P.fill('f-bwhen', P.peek('localInput(Date.now()+7200000)'));
  m = P.mark();
  await P.sheetClick('Record');
  assert.match(P.txt('f-bnote-err'), /Note what you saw/);
  assert.match(P.txt('f-bwhen-err'), /within the last 24 hours, not in the future/);
  assert.deepEqual(P.since(m), []);
  await P.fill('f-bnote', '₹212 of ₹300 used this month');
  await P.fill('f-bwhen', P.peek('localInput(Date.now()-3600000)'));
  await P.sheetClick('Record');
  const budget = P.only('nick_fury_record_budget_check', m);
  assert.deepEqual({...budget, observed_at: 'x'}, {action: 'nick_fury_record_budget_check', budget_ok: true, source: 'AWS Billing console', spend_note: '₹212 of ₹300 used this month', observed_at: 'x', confirm: true});
  assert.match(budget.observed_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:00[+-]\d\d:\d\d$/);
  assert.match(P.txt('toasts'), /Budget check recorded/);
  assert.match(P.txt('pepperReserve'), /Budget checked \(last 24 h\) Yes, within budget/);

  assert.match(P.txt('pepper-LinkedIn'), /Ready to reserve/);
  const pick = P.peek("data.fury.plan.pepper_marketing.channels.LinkedIn.policy.fingerprint");
  m = P.mark();
  await P.click('Hold next slot', 'pepper-LinkedIn');
  assert.match(P.sheet().body, /does not publish anything/);
  await P.sheetClick('Hold slot');
  assert.deepEqual(P.only('nick_fury_reserve_asset', m), {action: 'nick_fury_reserve_asset', day: P.mock.today, channel: 'LinkedIn', fingerprint: pick, confirm: true});
  assert.match(P.txt('toasts'), /LinkedIn slot held/);
  assert.match(P.txt('pepper-LinkedIn'), /Next slot covered/);
  assert.ok(!P.actionsSince(0).some(a => /publish/.test(a)), 'holding a slot never publishes');
});

test('pepper: a failed hand-off keeps the approval and offers a retry that sends the same ledger', async () => {
  const P = await boot({hash: '#growth', fail: ['nick_fury_sync_approved_assets']});
  const fp = sha256('retry text');
  await P.fill('assetHash', fp);
  for (const id of ['assetRights', 'assetTech', 'assetOwner']) await P.click(id);
  await P.click('assetSubmit');
  await P.sheetClick('Approve');
  assert.match(P.txt('toasts'), /Approved, but Pepper has not picked it up yet/);
  const first = P.bodies('nick_fury_sync_approved_assets')[0];
  P.mock.state.fail.delete('nick_fury_sync_approved_assets');
  await P.click('tab-health');
  assert.match(P.txt('pepperReserve'), /Not synced yet/);
  const m = P.mark();
  await P.click('Sync approved assets', 'pepperReserve');
  assert.deepEqual(P.only('nick_fury_sync_approved_assets', m), first);
  assert.match(P.txt('toasts'), /Pepper now sees 4 approved assets/);
  assert.throws(() => P.btn('Sync approved assets', 'pepperReserve'), /No visible button/);
});

test('hawkeye: the delivery record and per-channel publishing queue are shown', async () => {
  const P = await boot({hash: '#health', mock: {delivery: {status: 'SUBMITTED', day: '2026-12-09', channel: 'LinkedIn', group: 'grp_8f2a', approved_at: new Date(Date.now() - 3600000).toISOString()}}});
  const q = P.txt('hawkeyeQueue');
  assert.match(q, /LinkedIn today: Sent to the publishing tool, waiting for confirmation/);
  assert.match(q, /Publishing tool reference grp_8f2a/);
  assert.match(q, /LinkedIn 1 0 0 0 Checked/);
  assert.match(q, /Instagram 0 1 1 0 Checked/);
  assert.match(q, /YouTube — — — — Not checked/);
  const P2 = await boot({hash: '#health'});
  assert.match(P2.txt('hawkeyeQueue'), /LinkedIn today: Nothing sent today/);
});

test('brand-new account: no scary errors, CRM can be started empty, money still shown', async () => {
  const P = await boot({mock: {fresh: true}});
  const bad = /Check your (internet )?connection|temporarily unavailable/;
  const scary = P.doc.body._all(n => n.nodeType === 1 && /^state /.test(n.className || '') && bad.test(P.txt(n))).map(n => (n.parentNode && n.parentNode.id) || '?');
  assert.deepEqual(scary, [], 'panels showing a connection/outage error on a brand-new account');
  assert.doesNotMatch(P.txt('toasts'), bad);
  assert.match(P.txt('kpis'), /Cash received/);
  await P.click('tab-health');
  assert.match(P.txt('opsReport'), /no publishing log for this account yet/);
  assert.match(P.txt('nickFuryState'), /has not run today yet/);
  await P.click('tab-growth');
  assert.match(P.txt('postReport'), /no publishing log for this account yet/);
  await P.click('tab-clients');
  assert.match(P.txt('dealsList'), /No CRM yet/);
  const m = P.mark();
  await P.click('Start an empty CRM', 'dealsList');
  const manifest = {source: 'OWNER_REVIEWED', companies: [], contacts: [], deals: [], activities: []};
  assert.deepEqual(P.only('native_crm_import_preview', m), {action: 'native_crm_import_preview', manifest});
  await P.sheetClick('Start CRM');
  const c = P.only('native_crm_import_commit', m);
  assert.deepEqual({...c, digest: 'x'}, {action: 'native_crm_import_commit', manifest, revision: 0, digest: 'x', confirm: true});
  assert.match(P.txt('toasts'), /CRM started/);
  assert.match(P.txt('dealsList'), /No deals yet/);
  assert.match(P.txt('crmSummary'), /Companies 0/);
});

test('deals: a deal with no value can get one when it moves; currency-less deals explain why', async () => {
  const P = await boot({hash: '#clients', mock: {extraDeals: {['f'.repeat(64)]: {company_id: 'c', name: 'Legacy import · audit', stage: 'QUALIFIED', currency: '', amount: null, closed_at: null, campaign: ''}}}});
  const {d4} = P.ids;
  await P.click('Move forward', 'deal-' + d4);
  assert.match(P.sheet().body, /Deal value \(INR\), optional/);
  await P.fill('f-note', 'Scoping call done; they agreed the budget');
  await P.fill('f-amount', '₹1.2L');
  let m = P.mark();
  await P.sheetClick('Save');
  assert.match(P.txt('f-amount-err'), /number above 0, e\.g\. 150000 \(no currency symbol\)/);
  assert.deepEqual(P.since(m), []);
  await P.fill('f-amount', '1,20,000');
  await P.sheetClick('Save');
  assert.deepEqual(P.only('native_crm_deal_stage', m), {action: 'native_crm_deal_stage', revision: 7, confirm: true, id: d4, stage: 'PROPOSAL', note: 'Scoping call done; they agreed the budget', amount: '120000'});
  assert.match(P.txt('deal-' + d4), /₹1,20,000/);
  await P.click('Move forward', 'deal-' + 'f'.repeat(64));
  assert.match(P.sheet().body, /no currency, so its value cannot be set here yet/);
  assert.throws(() => P.$('f-amount'));
  await P.sheetClick('Cancel');
  assert.match(P.txt('deal-' + 'f'.repeat(64)), /Proposals need a deal currency/);
  await P.click('Move forward', 'deal-' + d4);
  await P.fill('f-note', 'short');
  await P.sheetClick('Save');
  assert.match(P.txt('f-note-err'), /at least 12 characters, now 5/);
});

test('growth: YouTube route says when there are not enough numbers; data source is labelled', async () => {
  const P = await boot({hash: '#growth', mock: {empty: true}});
  assert.match(P.txt('monetization'), /Fastest route: not enough numbers yet/);
  assert.doesNotMatch(P.txt('monetization'), /Fastest route for you/);
  const P2 = await boot({hash: '#growth'});
  assert.match(P2.txt('monetization'), /Fastest route for you: longer videos/);
  assert.match(P2.txt('monetization'), /Instagram.*Saves 410.*Shares 380/);
  assert.match(P2.txt('monetization'), /Source: numbers you entered/);
});

test('copy: dead controls and HubSpot wording are gone; no prompt() chains', () => {
  for (const id of ['salesR56', 'thorState', 'geminiWeek', 'orders']) assert.ok(!HTML.includes('id="' + id + '"'), '#' + id + ' still present');
  assert.doesNotMatch(HTML, /Video studio|focus cloud cost|Read-only operational preview/i);
  assert.doesNotMatch(HTML.replace(/vis\.coverage\?\.HubSpot/g, ''), /HubSpot/);
  assert.doesNotMatch(SCRIPTS[0], /\bprompt\(|\bconfirm\(|\balert\(/);
});

test('empty account: every section shows a helpful empty state', async () => {
  const P = await boot({mock: {empty: true}});
  await P.click('tab-clients');
  assert.match(P.txt('leadsList'), /No leads yet/);
  assert.match(P.txt('dealsList'), /No deals yet/);
  assert.match(P.txt('salesList'), /No conversations yet/);
  await P.click('tab-growth');
  assert.match(P.txt('monetization'), /YouTube.*Not entered yet/);
  assert.match(P.txt('analyticsKpis'), /Cash received \(30d, INR\) — Not connected/);
  assert.match(P.txt('analyticsState'), /not been collected yet.*switched off/);
  assert.match(P.txt('analyticsFunnel'), /Posts published \(30d\) —/);
});

test('load failure shows an error with Try again, which recovers; status pill warns', async () => {
  const P = await boot({hash: '#growth', fail: ['r5_growth_view']});
  assert.equal(P.txt('status'), 'Some data unavailable');
  assert.match(P.txt('monetization'), /FRIDAY is temporarily unavailable\. Nothing was changed/);
  assert.equal(P.$('monetization').firstChild.getAttribute('role'), 'alert');
  P.mock.state.fail.delete('r5_growth_view');
  const m = P.mark();
  await P.click('Try again', 'monetization');
  assert.deepEqual(P.actionsSince(m), ['r5_growth_view']);
  assert.match(P.txt('monetization'), /YouTube/);
});

test('API errors are explained in plain language; network failure is not silent', async () => {
  const P = await boot({hash: '#clients', intercept: async (url, init) => {
    const a = actionOf(init);
    if (a === 'sales_decide') return {ok: false, status: 400, json: async () => ({error: 'Draft expired'})};
    if (a === 'native_crm_deal_stage') throw new TypeError('Failed to fetch');
    return null;
  }});
  await P.click('Review & decide', 'sale-' + P.ids.s1);
  await P.sheetClick('Approve');
  assert.equal(P.sheet().error, 'FRIDAY could not accept this: Draft expired. Check the details and try again.');
  await P.sheetClick('Cancel');
  await P.click('Move forward', 'deal-' + P.ids.d1);
  await P.fill('f-note', 'Discovery call booked for Friday');
  await P.sheetClick('Save');
  assert.match(P.sheet().error, /Could not reach FRIDAY/);
});

test('401 locks the dashboard and wipes data', async () => {
  let deny = false;
  const P = await boot({intercept: async (url, init) => deny && actionOf(init) ? {ok: false, status: 401, json: async () => ({error: 'Unauthorized'})} : null});
  deny = true;
  await P.click('refresh');
  assert.ok(P.visible(P.$('login')) && !P.visible(P.$('workspace')) && !P.visible(P.$('tabs')));
  assert.match(P.txt('error'), /Your session ended/);
  assert.equal(P.peek('access'), '');
  assert.equal(P.$('todoList').children.length, 0);
  assert.equal(P.$('dialogue').children.length, 0);
});

test('race guard: a response that arrives after sign-out is discarded', async () => {
  let release, hold = false;
  const P = await boot({hash: '#growth', intercept: async (url, init) => {
    if (hold && actionOf(init) === 'r5_growth_view') { await new Promise(r => { release = r; }); }
    return null;
  }});
  hold = true;
  P.$('refresh').click();
  await P.settle(4000, 1);
  assert.ok(release, 'growth view in flight');
  P.$('googleLogout').click();
  await P.settle(4000, 1);
  assert.match(P.loc.assigned.at(-1), /\/logout\?client_id=/);
  assert.equal(P.sessionStorage.getItem('friday.next.pkce'), null);
  release();
  await P.settle();
  assert.equal(P.$('monetization').children.length, 0, 'stale data not rendered');
  assert.deepEqual(P.peek('data'), {}, 'stale data not kept in memory');
  assert.deepEqual(P.peek('loadErr'), {});
  assert.equal(P.txt('error'), 'Signed out.');
  assert.ok(P.visible(P.$('login')));
});

test('session expiry locks the page on time', async () => {
  const P = await boot({mock: {ttl: 2}});
  assert.ok(P.visible(P.$('workspace')));
  await sleep(2300);
  await P.settle();
  assert.ok(P.visible(P.$('login')));
  assert.match(P.txt('error'), /Your session expired/);
  await assert.rejects(vm.runInContext('request("status",{},"tok")', P.ctx), /session expired/);
});

test('auto-refresh reloads every loader but never while a dialog is open', async () => {
  const P = await boot();
  let m = P.mark();
  P.intervals[0].fn();
  await P.settle();
  assert.equal(P.since(m).length, Object.keys(P.peek('LOADERS')).length);
  await P.click(P.btn('Review', 'todoList'));
  m = P.mark();
  P.intervals[0].fn();
  await P.settle();
  assert.deepEqual(P.since(m), []);
});

// ---------------------------------------------------------------- coverage
test('coverage: the UI sends every allowlisted action, and nothing else', () => {
  const sent = new Set(ALL_PAGES.flatMap(p => p.mock.calls.map(c => c.action)));
  const P = ALL_PAGES[0];
  const {CHAT, FURY} = allowlist(), allow = new Set([...CHAT, ...FURY]);
  assert.deepEqual([...allow].filter(a => !sent.has(a)).sort(), [], 'allowlisted but never sent by the UI');
  assert.deepEqual([...sent].filter(a => !allow.has(a)).sort(), [], 'sent but not allowlisted');
});

(async () => {
  let failed = 0;
  for (const t of tests) {
    const before = ALL_PAGES.length, start = Date.now();
    try {
      await t.fn();
      for (const p of ALL_PAGES.slice(before)) assertClean(p);
      if (unhandled.length) throw unhandled.splice(0)[0];
      console.log('ok - ' + t.name + ' (' + (Date.now() - start) + 'ms)');
    } catch (e) {
      failed++;
      console.log('not ok - ' + t.name + '\n  ' + String(e && e.stack || e).split('\n').slice(0, 8).join('\n  '));
    }
  }
  console.log('\n' + (tests.length - failed) + '/' + tests.length + ' passed');
  process.exit(failed ? 1 : 0);
})();
